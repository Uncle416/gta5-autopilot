# GTA5 AutoPilot

**[Developer handoff · 2026-12-25](docs/HANDOFF.md)** · [Automated testing and roaming](docs/AUTOTEST.md) · [Vision evaluation](docs/VISION.md) (Chinese)

This branch includes unattended driving, local scene collection, paired vision evaluations and conversations in English as well as Chinese. Next, compare image-only and telemetry-assisted decisions on new traffic sequences.

English | [简体中文](README.zh-CN.md)

A natural-language navigation agent for **GTA V (Enhanced)**. You tell it where to go and how to change the trip, in plain language ("go to the airport, then the casino" / "skip the next stop"). An external Python agent turns that into a validated sequence of places, sends it to a C# mod over TCP, and the game's native NPC driving AI drives there stop by stop. The agent reports every failure back to the user explicitly instead of guessing.

The longer-term goal is a **multimodal game agent** that perceives the game screen with a vision-language model and decides what to do next. This repository is the language and control layer that such an agent needs.

## Windows update · 2026-12-24

Build the current plugin for Story Mode using [the Windows instructions](README.zh-CN.md#构建-开发者). Disable pausing on focus loss. Run **Start-Navigation.cmd** or **python -m agent.windows** from this repository with Python 3.9+. Skip both keys for offline keyword mode. Configured providers run a potentially billable startup check. Keys entered at the prompts last for the session.

Press **Num6** to open the conversation. Confirm a proposed route or style before execution. Esc dismisses an unconfirmed change. For local test stops, park at two road locations and run `python tools/smoke_test.py capture A` and `python tools/smoke_test.py capture B` respectively, then restart the assistant. Local captures and logs are excluded from Git.

| Capability | Code | Verification |
| --- | --- | --- |
| TCP v2, Windows chat and multi-stop navigation | C# and Python | Tested in Enhanced Story Mode with two captured stops, confirmation, four-second dwell, automatic continuation and final stop. |
| DeepSeek and Qwen | Python | Both passed startup checks. DeepSeek handled appending a stop, replacing the destination and changing speed through Num6 in Enhanced Story Mode. |
| Driving profiles and near-arrival timer | C# and Python | Observed comfort and sport changes, including a style-only request that kept the route. The car resumed after a red light. Num4/5 select comfort, standard, sport or wild (50/80/120/180 km/h targets). Only wild omits the traffic light flag. |
| Recovery and reference destinations | C# and Python | Initial player smoke test reported no major issues. Reverse clearance and all 30 new locations still need individual verification. The 2026-12-25 Python test run passed all 260 tests. |
| Random drives over the whole map | C# and Python | The game names an ordinary road in every 500 m square, and squares the car has not been to come first. So far this is tested against the simulated game only. Unattended drives on known roads ran for over an hour in the game. |
| Natural-language understanding accuracy | 60-case evaluation set | Measured 2026-12-01: DeepSeek (`deepseek-flash`) 59/60, median latency 0.96 s; Qwen (`qwen-plus`) 54/60, median 0.56 s, with 8 fallbacks after no valid tool call; keyword fallback (no model) 22/60. Raw results in `eval_results/`. The one case both models failed (new-13) was caused by an over-strict ambiguity check in the program; fixed, re-run pending |
| Place database `agent/places.json` (81 places) | Yes | The Windows launcher offers [30 approximate destinations](docs/PLACES.md) after confirmation. Other unverified placeholders still require capture. |

**What this project is not:** the driving itself is GTA V's built-in NPC AI (`TASK_VEHICLE_DRIVE_TO_COORD_LONGRANGE`), not a driving algorithm written here, and a list of places is not road-level path planning. An optional mode ([docs/VISION.md](docs/VISION.md), Chinese) lets a vision-language model describe the game window when asked. It can suggest a driving profile, which needs confirmation, but it does not steer or locate targets, so the project does not claim end-to-end visual navigation.

## English and Chinese

The assistant understands both languages at any time and answers in the one you write in. Place names, the Num6 window and the game subtitles follow.

- Run **Start-Vision-English.cmd** to start in English, or set `GTA_LANG=en`. Otherwise it starts in Chinese and switches with your first English sentence.
- A place name, a number or "ok" alone changes nothing. "speak English" or "用中文" fixes the language for the session.
- The window and the subtitles need the plugin built from this branch. With an older plugin their labels stay Chinese, and everything else works.
- Test reports and most of `docs/` are in Chinese.

The 60 evaluation requests also exist in English (`agent/evalset.en.jsonl`). They have not been run with a real model yet, so its accuracy in English is unknown. The keyword fallback alone gets 26 of 60.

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

The full failure-handling table (unknown places, mid-sentence changes, model timeouts, disconnects, missing acks, getting stuck, leaving the vehicle) is in [docs/AGENT.md](docs/AGENT.md).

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
| `docs/` | Protocol spec, agent behaviour, Windows acceptance checklist (in Chinese) |
| `nlu_sidecar/` | Legacy external NLU, to be removed once `agent/` is verified |

## Additional work

1. Re-run `agent.eval` to confirm the new-13 fix; tune the prompt for Qwen's failure modes (unstable tool-call format, picking a place instead of asking, dropping existing stops when editing).
2. Finish the 12-step Windows acceptance test; capture coordinates for common places.
3. Replace the mock game with replayed real logs so tests reflect real game behaviour.
4. Verify reverse clearance in obstructed scenarios. Outside the 40 m arrival zone, reissue after 12 s without movement. At 24 s check for a wall, nearby traffic and rear clearance before a brief reverse (up to 600 ms). Otherwise reissue only. Red lights reset the timer, and a queue behind a stopped driver delays these steps for up to 60 s. The 90 s stuck fallback remains. If the game driver rocks to and fro within 5 m for 15 s, the same check runs every 15 s and the reverse lasts up to 1.4 s; after 90 s the car counts as stuck.
5. **Perception:** on-demand scene questions and conditional profile changes work in a first in-game run. See the [handoff](docs/HANDOFF.md) for the traffic evaluation and remaining gaps.

## Known issues

- While the agent holds its lock waiting for an ack, "stop" can be delayed by up to 3 seconds.
- When the queue contains map-selected stops (no place id), the trip can only be appended to or replaced, not reordered.
- **Reconnect** (2026-12-24). The CLI and Windows launcher now use a single retry loop. A failed state probe closes its socket before retrying. A restored connection checks the current trip and registers Num6 again on Windows. Unconfirmed plans and old automatic continuation timers are discarded. If disconnected at a stop, check status and continue manually.

## Requirements and in-game controls

- GTA V Enhanced (Epic Games) v1.0.1158.16, [Script Hook V](https://www.dev-c.com/gtav/scripthookv/) (Enhanced), [Script Hook V .NET Enhanced v3](https://github.com/Chiheb-Bacha/ScriptHookVDotNetEnhanced/releases). Steam Enhanced should work but is untested; Legacy is untested. FiveM / GTA Online are not supported.
- Build: .NET SDK 8.0 (x86) targeting .NET Framework 4.8, then copy `GTA5AutoPilot.dll` into the game's `scripts/` folder. See the Chinese README for exact commands.

| Key | Action |
| --- | --- |
| Num0 | Toggle autopilot |
| Num1 | Continue to the next stop |
| Num2 | Stop navigation |
| Num3 | Hold to show the waypoint queue |
| Num4 / Num5 | Driving style down / up (comfort → standard → sport → wild) |
| Num6 | Navigation chat with the Windows agent |
| Decimal (.) | Emergency stop |

Known limitations: GTA V keeps only one map marker at a time, so waypoints are added one by one; lane choice and detours are decided by the game's AI and cannot be controlled precisely.
