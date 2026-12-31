# GTA5 AutoPilot: technical overview

New here? Start with the [introduction](../README.md).

[Automated testing and roaming](AUTOTEST.md) · [Vision evaluation](VISION.md) (Chinese)

English | [简体中文](TECHNICAL.zh-CN.md)

A natural-language navigation agent for **GTA V (Enhanced)**. You tell it where to go and how to change the trip, in plain language ("go to the airport, then the casino" / "skip the next stop"). An external Python agent turns that into a validated sequence of places, sends it to a C# mod over TCP, and the game's native NPC driving AI drives there stop by stop. The agent reports every failure back to the user explicitly instead of guessing.

The longer-term goal is a **multimodal game agent** that perceives the game screen with a vision-language model and decides what to do next. This repository is the language and control layer that such an agent needs.

## Results so far

### Long drives in the real game

Say "drive the whole map" once and confirm. The car then goes from stop to stop, and places it has not seen come first. The assistant adds new stops, notices trouble and deals with it. These are the five drives of more than 45 minutes on 25 December 2026:

| Start | Length | Stops reached | Trouble on the way |
| --- | --- | --- | --- |
| 13:14 | 57 min, 18.9 km | 10 | One false "stuck" alarm in a queue, since fixed |
| 14:21 | 89 min, 31.5 km | 17 | None |
| 16:02 | 199 min, 109.7 km | 19 | Drove in circles for over 30 minutes, skipped by hand. Automatic detection was added after this |
| 22:23 | 66 min, 44.2 km | 14 | Boxed in on a narrow mountain road, rescued without help |
| 23:37 | 93 min, 54.0 km | 18 | Drove in circles, detected and skipped without help after about 2.5 minutes |

During these drives the plugin made the car and the player invincible. Since version 2.0 this is off unless `Protection` in `GTA5AutoPilot.ini` is set to true, or you turn it on when starting from the terminal or by saying "turn on protection". The steering is done by the game's own driver, not by this project.

### Stuck, or driving in circles

- **Stuck.** Waiting at a red light or in a queue is told apart from being stuck. When something blocks the way, the car backs up and takes the purple GPS line to the same stop. If it still gets stuck, it is put back on a free road, repaired, and tries that stop once more. Only then is a stop skipped, and only one the assistant chose itself. Backing up and going round has not been tried in the game yet.
- **In circles.** Passing the same spot in the same direction for the fourth time on the way to one stop counts as circling. One cause was in the plugin: on a detour it sent the driver off again every six seconds. That is fixed, but the car circled once more afterwards, so it is not the whole explanation.
- **Next step, not yet seen working in the game.** After circling, the plugin leads the driver along the purple GPS line in hops of about 350 m. Only if that fails is a random stop skipped. For a stop you named yourself, the assistant tells you instead.

### Picture tests marked by the game

While driving, the assistant can save a picture every 20 seconds together with what the game itself knows: where the cars and people are, and whether we are waiting at a red light. That gives questions with known answers and no labelling by hand. Questions the measurement cannot settle are left out.

1. **First 88 pictures.** The model took cars in other lanes for the car ahead. Explaining the lanes in the question raised its score on that question from 70% to 83%.
2. **120 new pictures**, half city and half country, half light and half dark. The country and the dark were no harder. The real weakness was distance: cars looked closer to the model than they were.
3. **120 more new pictures**, asked with a reworded question to three models, all without thinking:

| Score (always giving the same answer = 50%) | qwen3-vl-plus | qwen3.7-plus | qwen4-max |
| --- | --- | --- | --- |
| Car ahead within 30 m? | 78% | 98% | **97%** |
| Waiting at a red light? | 90% | 86% | 89% |
| Pedestrian within 20 m? | 96% | 84% | **97%** |
| Near or far, when there is a car | 22 of 55 | 43 of 53 | **45 of 51** |
| Median time per picture | 1.1 s | 1.8 s | 1.6 s |

The assistant now uses qwen4-max. The gain on the car ahead is far beyond chance, while the differences between the two larger models are not. The pictures come from only a few drives, and these are multiple-choice questions, so the scores do not carry over to free descriptions. Details are in [docs/VISION.md](VISION.md) (Chinese).

## Windows setup and status

Build the current plugin for Story Mode using [the Windows instructions](TECHNICAL.zh-CN.md#构建-开发者). Disable pausing on focus loss. Run **Start-Navigation.cmd** or **python -m agent.windows** from this repository with Python 3.9+. Skip both keys for offline keyword mode. Configured providers run a potentially billable startup check. Keys entered at the prompts last for the session. The Qwen key is asked for once and also used for vision; if Qwen rejects it, you can type another one at once.

Press **F9** or **Num6** to open the conversation. Confirm a proposed route or style before execution. Esc dismisses an unconfirmed change. Tab switches between Chinese and English input. After you click back into the game, the window closes by itself within seconds and keeps what you had typed; while it is still open, the same key gives it the keyboard again. For local test stops, park at two road locations and run `python tools/smoke_test.py capture A` and `python tools/smoke_test.py capture B` respectively, then restart the assistant. Local captures and logs are excluded from Git.

The installed package needs no terminal. The game folder then holds `GTA5AutoPilot`, with its own Python and the assistant. About 2 seconds into the game the plugin starts `python -m agent.background` without a window. The assistant reads the key from `scripts/GTA5AutoPilot.ini` itself, so it is on no command line and in no log. The plugin holds its standard input: when the game ends, crashes or reloads its scripts, the pipe closes and the assistant ends. An assistant started by hand, such as `Start-Vision-English.cmd`, takes over from it. With `Vision = true` and a Qwen key in the ini file it can also look at the screen. Scaling and JPEG come from GDI+ in Windows (`agent/screen.py`), so numpy and OpenCV are not needed. Its logs are in `%LOCALAPPDATA%\GTA5AutoPilot\logs`, the last 30 sessions.

| Capability | Code | Verification |
| --- | --- | --- |
| TCP v2, Windows chat and multi-stop navigation | C# and Python | Tested in Enhanced Story Mode with two captured stops, confirmation, four-second dwell, automatic continuation and final stop. |
| DeepSeek and Qwen | Python | Both passed startup checks. DeepSeek handled appending a stop, replacing the destination and changing speed through Num6 in Enhanced Story Mode. |
| Driving profiles and near-arrival timer | C# and Python | Observed comfort and sport changes, including a style-only request that kept the route. The car resumed after a red light. Num4/5 select comfort, standard, sport or wild (50/80/120/180 km/h targets). Only wild omits the traffic light flag. |
| Getting unstuck | C# and Python | Being put back on the road works in the game. Backing away from an obstacle does not work well enough yet: on 26 December the car backed up about 2 m from a bollard, drove into it again, and the player had to take over. It now backs up 3.5 m. On 31 December the car stood in front of an iron gate for three minutes: the probes saw no wall between the bars, and every new order led through the gate again. The car now follows the GPS line after backing up, with aims about 100 m apart at first. When the vision model sees what blocks the way, this starts after about 10 seconds instead of 24, and the car backs up to 8 m. Covered by rule tests and the mock game, not yet tried in the game. |
| Closed barrier arms | C# | The game's driver sometimes waits for ever at one. The plugin then rolls the car through at up to 4 m/s after 6 seconds, but not at the army base, the prison or railway crossings. Covered by rule tests, not yet seen in the game. |
| Random drives over the whole map | C# and Python | The game names an ordinary road in every 500 m square, and squares the car has not been to come first. In the game the car has left the city, reached the northern end of the map and seen 155 squares by the end of 25 December. The whole map has not been covered yet. |
| "Stop up ahead" | C# and Python | Pulls over, keeps the trip and drives on after "continue". Worked in the game on 26 December, at a city kerb and on a dirt road. A roadside full of parked cars has not come up yet. |
| Automatic tests | Python and C# | 308 Python tests passed on 2026-12-26, as did the C# driving rule tests. They need neither the game nor a key. |
| Natural-language understanding accuracy | 60-case evaluation set | Measured 2026-12-01: DeepSeek (`deepseek-flash`) 59/60, median latency 0.96 s; Qwen (`qwen-plus`) 54/60, median 0.56 s, with 8 fallbacks after no valid tool call; keyword fallback (no model) 22/60. Raw results in `eval_results/`. The one case both models failed (new-13) was caused by an over-strict ambiguity check in the program; fixed, re-run pending |
| Place database `agent/places.json` (81 places) | Yes | All 81 were visited by the car and compared with pictures or seen in the game ([docs/PLACES.md](PLACES.md), Chinese). |

**What this project is not:** the driving itself is GTA V's built-in NPC AI (`TASK_VEHICLE_DRIVE_TO_COORD_LONGRANGE`), not a driving algorithm written here, and a list of places is not road-level path planning. An optional mode ([docs/VISION.md](VISION.md), Chinese) lets a vision-language model describe the game window when asked. It can suggest a driving profile, which needs confirmation, but it does not steer or locate targets, so the project does not claim end-to-end visual navigation.

## English and Chinese

The assistant understands both languages at any time and answers in the one you write in. Place names, the Num6 window and the game subtitles follow.

- Run **Start-Vision-English.cmd** to start in English, or set `GTA_LANG=en`. Otherwise it starts in Chinese and switches with your first English sentence.
- A place name, a number or "ok" alone changes nothing. "speak English" or "用中文" fixes the language for the session.
- The window and the subtitles need the plugin built from this branch. With an older plugin their labels stay Chinese, and everything else works.
- Test reports and most of `docs/` are in Chinese.

The 60 evaluation requests also exist in English (`agent/evalset.en.jsonl`). They have not been run with a real model yet, so its accuracy in English is unknown. The assistant was first used in English in the game on 26 December 2026. The keyword fallback alone gets 26 of 60.

## Stopping on the way

Say "pull over" or "stop up ahead" while driving. The car stops at the roadside further on and keeps the trip, and "continue" drives on. Plain "stop" is different: it ends the trip. To stop at once, press Num2.

Say "check the places" to visit the places whose coordinates nobody has verified. At each one the camera turns once around for four pictures, which stay on this computer until someone compares them with the place ([docs/PLACES.md](PLACES.md), Chinese).

## Architecture

```text
User (types in a terminal)
  → agent/   external Python process, on the same Windows machine as the game
       fixed phrases (stop / cancel / continue / skip / retry / where am I) are matched locally, no model call
       everything else goes to a cloud LLM (DeepSeek / Qwen via OpenAI-compatible APIs, with fallback)
       the model must pick exactly one of 6 tools and may only output place ids; coordinates come from places.json
       every route change is read back to the user and needs confirmation
  → TCP 127.0.0.1:21556 (protocol v2, one JSON object per line)
  → C# mod: deterministic execution only; updates the queue and issues driving tasks on the game's script thread
  → GTA V native AI driving
  → events and heartbeats flow back to the agent, which reports them and decides what to do next
```

## Design decisions

- **Constrained tool calling.** The LLM chooses one of six tools: `set_style`, `propose_route`, `roam`, `ask_user`, `control` or `say`. Two more are offered when they apply: `inspect_scene`, and `answer_plan` while a plan waits for your answer. `propose_route` always returns the *complete remaining trip*, so creating, appending, removing, replacing and inserting stops share one representation; the program diffs it against the live queue in the game.
- **The model never produces coordinates.** It outputs place ids only. Ids are validated against the place database; invented ids trigger one retry with the error message, then a fallback.
- **Ambiguity is resolved by asking, not guessing.** Generic places with several candidates ("hospital", "police station", "home") always lead to a follow-up question, even if the model picked one.
- **Graceful degradation.** If both LLM providers time out or fail, the agent falls back to a keyword mode that only accepts simple "go to A then B" sentences, labels itself clearly and always asks for confirmation. Sentences that look like edits ("not", "change", "add") are rejected rather than guessed.
- **Three separate states.** A successful socket write, a received `ack` and a received `arrived` event are tracked separately; the agent never reports success it has not observed.
- **Safety-first controls.** "Stop" is handled locally without waiting for the network, and a late model response arriving after "stop" is discarded so it cannot restart navigation.

The full failure-handling table (unknown places, mid-sentence changes, model timeouts, disconnects, missing acks, getting stuck, leaving the vehicle) is in [docs/AGENT.md](AGENT.md).

## Quick start

Requires Python 3.9+. No third-party dependencies.

```bash
# Tests (no game, no API keys needed)
python -m unittest discover -s tests -v          # protocol, agent and Windows launcher tests

# Measure real-model understanding accuracy (no game needed)
export DEEPSEEK_API_KEY=...
export DASHSCOPE_API_KEY=...
python -m agent.eval --provider deepseek --out eval-deepseek.jsonl
python -m agent.eval --provider qwen --out eval-qwen.jsonl
python -m agent.eval --cases agent/evalset.en.jsonl              # the same requests in English

# Chat with the mock game server
python tools/mock_game.py --port 21777 --speedup 20             # terminal A
python -m agent.cli --port 21777 --allow-unverified             # terminal B

# Real game (Windows, mod loaded)
python tools/smoke_test.py state                 # check the protocol end to end; see docs/WINDOWS_SMOKE_TEST.md
python -m agent.capture --list                   # places whose coordinates are not yet captured
python -m agent.capture casino                   # run while parked at the place
python -m agent.cli
```

API keys are read from environment variables only. Never commit them.

## Repository layout

| Path | Contents |
| --- | --- |
| `phase1_rule_based/GTA5AutoPilot/` | C# mod (Script Hook V .NET v3): entry point, waypoint state machine, TCP server, driving modules |
| `agent/` | Navigation agent: place database, LLM client, intent parsing, dialogue and execution, CLI, coordinate capture, evaluation |
| `tools/` | Protocol client, Windows smoke test, mock game server |
| `tests/` | Protocol and agent unit / integration tests |
| `autotest/` | A [test agent](AUTOTEST.md) that talks to the assistant in place of a person, and the picture tests (`python -m autotest.sight`, `autotest.find`, `autotest.why`; `autotest.speed` compares faster ways to answer), a report on what went wrong on past drives (`python -m autotest.patrol`), and a check of what the vision model said while the car stood (`python -m autotest.shadow`) |
| `docs/` | Protocol spec, agent behaviour, Windows acceptance checklist (in Chinese) |
| `nlu_sidecar/` | Legacy external NLU, to be removed once `agent/` is verified |

## Additional work

1. Re-run `agent.eval` to confirm the new-13 fix; tune the prompt for Qwen's failure modes (unstable tool-call format, picking a place instead of asking, dropping existing stops when editing).
2. Finish the 12-step Windows acceptance test.
3. Replace the mock game with replayed real logs so tests reflect real game behaviour.
4. Check in the game that backing up frees the car. Outside the 40 m arrival zone, the order is sent again after 12 s without movement. At 24 s the plugin checks for an obstacle in front, nobody nearby and free ground behind, then backs up 3.5 m at up to 2 m/s. In both cases the car then follows the GPS line. Red lights reset the timer, and a queue behind a stopped driver holds these steps back. If the car rocks to and fro within 5 m, the check runs every 15 s. After 90 s the car counts as stuck.
5. **Perception:** on-demand scene questions and conditional profile changes work in a first in-game run. See [vision evaluation](VISION.md) (Chinese) for the scores and remaining gaps.

## Known issues

- While the agent holds its lock waiting for an ack, "stop" can be delayed by up to 3 seconds.
- When the queue contains map-selected stops (no place id), the trip can only be appended to or replaced, not reordered.
- **Reconnect** (2026-12-24). The CLI and Windows launcher now use a single retry loop. A failed state probe closes its socket before retrying. A restored connection checks the current trip and registers Num6 again on Windows. Unconfirmed plans and old automatic continuation timers are discarded. If disconnected at a stop, check status and continue manually.

## Requirements and in-game controls

- GTA V Enhanced (Epic Games) v1.0.1158.16, [Script Hook V](https://www.dev-c.com/gtav/scripthookv/) (Enhanced), [Script Hook V .NET Enhanced v3](https://github.com/Chiheb-Bacha/ScriptHookVDotNetEnhanced/releases). Steam Enhanced should work but is untested; Legacy is untested. FiveM / GTA Online are not supported.
- Build: .NET SDK 8.0 (x86) targeting .NET Framework 4.8, then copy `GTA5AutoPilot.dll` and `GTA5AutoPilot.ini` into the game's `scripts/` folder. After a commit and a Release build, `python tools/package.py` makes the zip for people who do not compile. The first time, download the official Python archive named in that script to `build/python/`; and install windows-capture 2.0.1 to `.vision-deps`; both checksums are verified. See the [Chinese page](TECHNICAL.zh-CN.md#构建-开发者) for exact commands.

| Key | Action |
| --- | --- |
| Num0 | Toggle autopilot |
| Num1 | Continue to the next stop |
| **F11** or Num2 | Stop navigation |
| Num3 | Hold to show the waypoint queue |
| Num4 / Num5 | Driving style down / up (comfort → standard → sport → wild) |
| **F9** or Num6 | Navigation chat with the Windows agent |
| Decimal (.) | Emergency stop |

Known limitations: GTA V keeps only one map marker at a time, so waypoints are added one by one; lane choice and detours are decided by the game's AI and cannot be controlled precisely.
