# Data center hall twin

A data center hall generated in Blender from a rack list, plus a local model that answers questions about it. Built as a portfolio piece for local, private AI in construction and facilities work.

![The hall, status view: each rack lit by its delivery stage](renders/hall-hero-photoreal.jpg)

![Plan view: every rack's stage at once](renders/hall-plan-status.jpg)

**What it shows**
- Blender used as a Python scriptable 3D engine, not only a render step: the whole hall comes from a CSV.
- Raised floor with perforated tiles in the cold aisles, racks in paired rows facing the cold aisles, hot aisle containment, cooling units, hung fiber and power trays, row signs.
- Each rack's top strip is colored by power draw (blue low, red high). Beacons mark alarms (red), maintenance (amber) and racks whose two power feeds are out of balance (orange).
- `hall.json` holds every rack with its position and attributes. `ask_hall.py` sends it to a model running on the same machine or the private Tailscale network, so questions like "which racks on row C draw more than 10 kW?" get answered without any data leaving the site.

**Vendor view (`--color-by status`)**
On a build, the vendor side lives in submittal logs and delivery trackers. The status view turns that list into the hall: every rack shows its stage (submittal open, late, on the way, delivered, installed), racks not on site yet are drawn as tinted outlines where they will go, and a magenta beacon marks any rack drawing more than its design power budget. A top down plan view (`hall-plan.png`) shows the whole hall at once. Ask it "what's late in row C", "which racks are still waiting on delivery", "what's late from VENDOR_D" or "which racks go over their power budget"; every answer is computed from the list and shows its query.

Extra columns for this view: `vendor,kw_budget,submittal,delivery,install,need_by,eta` (`submittal` approved, in_review or revise_resubmit; `delivery` delivered, in_transit or not_shipped; `install` installed, set_in_place or not_started; dates YYYY-MM-DD). They are optional, so an older rack list still builds. The synthetic list uses placeholder vendors and a data date of 2027-02-01.

Status view test on a home PC (same model): 8 of 8 correct after one prompt fix. Before the fix, "how many racks have an open submittal" counted only in_review racks (7, truth 11); the planner now treats an open submittal as anything not approved.

`renders/hall-*-photoreal.jpg` are a photoreal pass of the status renders made with an image model (Seedream 5.5 via Higgsfield, about 1.5 credits each). They are for presentation only: the Blender renders and the plan view are the source of truth for which rack is in which state.

**Data:** the default rack list is synthetic (seeded). No real site, client or vendor data is in this folder.

## Run

```
blender -b --factory-startup --python build_hall.py -- --out out            # stills, hall.json, hall.glb, hall.blend
blender -b --factory-startup --python build_hall.py -- --out out --video    # plus a 12 s flythrough MP4
blender ... -- --out out --racks my_racks.csv                               # your own rack list
python ask_hall.py out/hall.json "Which racks have unbalanced feeds?"
```

Rack list columns: `rack_id,row,position,kw,pdu_a_kw,pdu_b_kw,u_used,status,role` (`status` is ok, maintenance or alarm).

On Windows with the Microsoft Store build of Blender, call `blender-launcher.exe` from `%LOCALAPPDATA%\Microsoft\WindowsApps` (the store `blender.exe` can't be run directly). The launcher detaches, so use `run_logged.py`, which writes the output to `run.log`.

## How "ask the hall" stays accurate
A 7B model reading a 72 row table guesses: in the first test it invented two GPU racks and missed an alarm. So the model never does the math:
1. The model turns the question into a small JSON query (filters, sort, total, max).
2. Python runs the query on `hall.json`, so every rack ID and number is computed.
3. The model phrases the result in a sentence, and a check rejects the sentence unless it names exactly the matched racks and quotes the computed number. If it fails, the plain computed answer is shown instead.
4. The query is printed under every answer, so anyone can audit how it was answered.

Tested on a home PC with `qwen2.5:7b-instruct-q4_K_M` (8 GB consumer GPU), served on a private network address only: 8 of 8 test questions correct against the data, including a refusal for an off topic question, about 1 s each once the model is loaded.

## Outputs
| File | Use |
| --- | --- |
| `hall-hero.png` | overhead three quarter view |
| `hall-aisle.png` | eye level in a cold aisle |
| `hall-plan.png` | status view only: straight down, every rack's stage at once |
| `hall-flythrough.mp4` | down the aisle, then up and over the hall |
| `hall.glb` | web viewer (three.js or `<model-viewer>`) |
| `hall.json` | rack data for the local model |

## Next steps
1. Read real inputs: a rack elevation export from a DCIM tool, or a floor plan PDF traced into the CSV.
2. Live status: color strips from a sensor feed instead of the CSV.
3. Put the GLB in an interactive viewer on the work page, with the question box beside it.
