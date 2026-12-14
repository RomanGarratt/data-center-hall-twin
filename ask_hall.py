"""Ask questions about the hall in plain English, answered by a local model.

    python ask_hall.py out/hall.json "Which racks in row C draw more than 10 kW?"
    python ask_hall.py out/hall.json            # interactive

Nothing goes to the internet: the rack table goes only to an Ollama server on this machine
or on the private Tailscale network (100.64.0.0/10).
Uses OLLAMA_URL, else OLLAMA_HOST, else localhost. OLLAMA_MODEL picks the model.
The model only turns the question into a query; Python does the filtering and math,
so every number is computed, not generated, and the query is printed for audit.
Standard library only.
"""

import ipaddress
import json
import re
import os
import sys
import urllib.parse
import urllib.request

_host = os.environ.get("OLLAMA_URL") or os.environ.get("OLLAMA_HOST") or "127.0.0.1:11434"
OLLAMA = _host if _host.startswith("http") else f"http://{_host}"
MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5:7b-instruct-q4_K_M")


def _private(url):
    host = urllib.parse.urlparse(url).hostname or ""
    if host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip in ipaddress.ip_network("100.64.0.0/10")


if not _private(OLLAMA):
    sys.exit("OLLAMA_URL must be this machine or a Tailscale address; the hall data stays private.")


FIELDS = ["rack_id", "row", "position", "role", "kw", "pdu_a_kw", "pdu_b_kw", "imbalance", "u_used", "status", "faces",
          "vendor", "kw_budget", "over_budget", "submittal", "delivery", "install", "need_by", "eta", "days_late",
          "late", "stage"]
NUMERIC = {"position", "kw", "pdu_a_kw", "pdu_b_kw", "imbalance", "u_used", "kw_budget", "days_late"}
OPS = {
    "eq": lambda a, b: str(a).lower() == str(b).lower(),
    "ne": lambda a, b: str(a).lower() != str(b).lower(),
    "gt": lambda a, b: a > b,
    "ge": lambda a, b: a >= b,
    "lt": lambda a, b: a < b,
    "le": lambda a, b: a <= b,
}

PLANNER = (
    "Turn a question about a data center hall into a JSON query. Do not answer it.\n"
    "Each rack has fields: rack_id (like C06), row (A to F), position (1 to 12), "
    "role (compute, storage, network, gpu), kw (total draw), pdu_a_kw, pdu_b_kw, "
    "imbalance (0 to 1, above 0.3 means unbalanced feeds), u_used (rack units used, of 42), "
    "status (ok, maintenance, alarm), faces (north or south).\n"
    "Project fields: vendor (VENDOR_A to VENDOR_D), kw_budget (design kW), over_budget (yes or no, "
    "kw above kw_budget), submittal (approved, in_review, revise_resubmit), delivery (delivered, "
    "in_transit, not_shipped), install (installed, set_in_place, not_started), need_by and eta "
    "(dates as YYYY-MM-DD), days_late (number), late (yes or no), stage (submittal_open, late, "
    "on_the_way, delivered, installed).\n"
    'For "waiting on delivery" use delivery ne delivered. For "late" use late eq yes. '
    'For "over the power budget" use over_budget eq yes. '
    'An "open" or "outstanding" submittal is submittal ne approved (it covers in_review and revise_resubmit).\n'
    'Reply with JSON only: {"filters": [{"field": ..., "op": "eq|ne|gt|ge|lt|le", "value": ...}], '
    '"sort": {"field": ..., "desc": true} or null, "limit": number or null, '
    '"aggregate": "list|count|sum_kw|avg_kw|max_kw|min_kw"}.\n'
    "Use aggregate list when the question asks which racks; sum_kw for total load; "
    'max_kw for "draws the most". All filters must match (AND). '
    'If the question is not about racks, reply {"unsupported": true}.'
)


def chat(messages, json_mode=False):
    body = {"model": MODEL, "stream": False, "options": {"temperature": 0}, "messages": messages}
    if json_mode:
        body["format"] = "json"
    req = urllib.request.Request(f"{OLLAMA}/api/chat", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        return json.load(resp)["message"]["content"].strip()


def run_query(hall, q):
    """The model only plans; this code does every filter and every sum, so the numbers are exact."""
    racks = hall["racks"]
    for f in q.get("filters") or []:
        field, op, value = f.get("field"), f.get("op", "eq"), f.get("value")
        if field not in FIELDS or op not in OPS:
            raise ValueError(f"unsupported filter {f}")
        if field in NUMERIC:
            value = float(value)
        racks = [r for r in racks if field in r and OPS[op](r[field], value)]
    s = q.get("sort")
    if s and s.get("field") in FIELDS:
        racks = sorted(racks, key=lambda r: r[s["field"]], reverse=bool(s.get("desc", True)))
    if q.get("limit"):
        racks = racks[: int(q["limit"])]
    agg = q.get("aggregate", "list")
    kws = [r["kw"] for r in racks]
    result = {"matched": [{k: r.get(k) for k in FIELDS if k in r} for r in racks], "count": len(racks)}
    if agg == "sum_kw":
        result["sum_kw"] = round(sum(kws), 1)
    elif agg == "avg_kw" and kws:
        result["avg_kw"] = round(sum(kws) / len(kws), 2)
    elif agg in ("max_kw", "min_kw") and racks:
        pick = (max if agg == "max_kw" else min)(racks, key=lambda r: r["kw"])
        result[agg] = {"rack_id": pick["rack_id"], "kw": pick["kw"]}
    return result


def ask(hall, question, show_query=False):
    plan = json.loads(chat([{"role": "system", "content": PLANNER}, {"role": "user", "content": question}], json_mode=True))
    if plan.get("unsupported"):
        return "That question isn't about the racks in this hall, so the hall data can't answer it."
    result = run_query(hall, plan)
    answer = chat([
        {"role": "system", "content": "Answer the question in one or two plain sentences using only the result given. "
         "Use every rack ID in the result and copy numbers exactly. Do not add anything that is not in the result."},
        {"role": "user", "content": f"Question: {question}\nResult: {json.dumps(result)}"},
    ])
    answer = checked(answer, result, plan.get("aggregate", "list"))
    return f"{answer}\n  query: {json.dumps(plan)}" if show_query else answer


def plain(result):
    ids = [r["rack_id"] for r in result["matched"]]
    parts = [f"{result['count']} rack(s) match" + (f": {', '.join(ids)}." if ids else ".")]
    for key in ("sum_kw", "avg_kw"):
        if key in result:
            parts.append(f"{key.split('_')[0].title()} draw: {result[key]} kW.")
    for key in ("max_kw", "min_kw"):
        if key in result:
            parts.append(f"{'Highest' if key == 'max_kw' else 'Lowest'}: {result[key]['rack_id']} at {result[key]['kw']} kW.")
    return " ".join(parts)


def checked(answer, result, aggregate):
    """Trust the model's wording only if it matches the computed result; otherwise use the plain answer.
    A list must name exactly the matched racks. A total, average, max or min must quote the computed
    number and may only name racks from the result."""
    named = set(re.findall(r"\b[A-Z]\d{2}\b", answer))
    matched = {r["rack_id"] for r in result["matched"]}
    if aggregate == "list":
        return answer if named == matched else plain(result)
    if named - matched:
        return plain(result)
    key = {"sum_kw": "sum_kw", "avg_kw": "avg_kw", "count": "count"}.get(aggregate)
    if aggregate in ("max_kw", "min_kw") and aggregate in result:
        value = result[aggregate]["kw"]
    elif key and key in result:
        value = result[key]
    else:
        return answer
    return answer if f"{value:g}" in answer.replace(",", "") else plain(result)


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    with open(sys.argv[1]) as f:
        hall = json.load(f)
    if len(sys.argv) > 2:
        print(ask(hall, " ".join(sys.argv[2:]), show_query=True))
        return
    while True:
        try:
            q = input("ask the hall> ").strip()
        except EOFError:
            break
        if q:
            print(ask(hall, q, show_query=True), "\n")


if __name__ == "__main__":
    main()
