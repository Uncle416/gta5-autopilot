# GTA5 AutoPilot

English | [简体中文](README.zh-CN.md)

A natural-language navigation agent for **GTA V (Enhanced)**. You tell it where to go and how to change the trip, in plain language ("go to the airport, then the casino" / "skip the next stop"). An external Python agent turns that into a validated sequence of places, sends it to a C# mod over TCP, and the game's native NPC driving AI drives there stop by stop. The agent reports every failure back to the user explicitly instead of guessing.

The longer-term goal is a **multimodal game agent** that perceives the game screen with a vision-language model and decides what to do next. This repository is the language and control layer that such an agent needs.

## Windows update · 2026-12-24

Build the current plugin for Story Mode using [the Windows instructions](README.zh-CN.md#构建-开发者). Disable pausing on focus loss. Run **Start-Navigation.cmd** or **python -m agent.windows** from this repository with Python 3.9+. Skip both keys for offline keyword mode. Configured providers run a potentially billable startup check. Keys entered at the prompts last for the session.

Press **Num6** to open the conversation. Confirm a proposed route or style before execution. Esc dismisses an unconfirmed change. For local test stops, park at two road locations and run `python tools/smoke_test.py capture A` and `python tools/smoke_test.py capture B` respectively, then restart the assistant. Local captures and logs are excluded from Git.

| Capability | Code | Verification |
| --- | --- | --- |
| TCP v2, Windows chat and multi-stop navigation | C# and Python | Tested in Enhanced Story Mode with two captured stops, confirmation, four-second dwell, automatic continuation and final stop. |
| DeepSeek and Qwen | Python | Both passed startup checks in an earlier session. The latest chat run used offline mode. |
| Driving profiles and near-arrival timer | C# and Python | Local regression tests passed. In-game retest pending. Num4/5 select comfort, standard, sport or wild (50/80/120/180 km/h targets). Only wild omits the traffic light flag. |

| Natural-language understanding accuracy | 60-case evaluation set | Measured 2026-12-01: DeepSeek (`deepseek-flash`) 59/60, median latency 0.96 s; Qwen (`qwen-plus`) 54/60, median 0.56 s, with 8 fallbacks after no valid tool call; keyword fallback (no model) 22/60. Raw results in `eval_results/`. The one case both models failed (new-13) was caused by an over-strict ambiguity check in the program; fixed, re-run pending |
| Place database `agent/places.json` (51 places) | Yes | Coordinates not yet captured in-game; the agent refuses to navigate to unverified places by default |

**What this project is not:** the driving itself is GTA V's built-in NPC AI (`TASK_VEHICLE_DRIVE_TO_COORD_LONGRANGE`), not a driving algorithm written here, and a list of places is not road-level path planning. The model does not see the game screen yet, so the project does not claim vision-language or end-to-end visual navigation.

## Architecture

```text
User (types in a terminal)
  → agent/   external Python process, on the same Windows machine as the game
       fixed phrases (stop / cancel / continue / skip / retry / where am I) are matched locally, no model call
       everything else goes to a cloud LLM (DeepSeek / Qwen via OpenAI-compatible APIs, with fallback)
       the model must pick exactly one of 4 tools and may only output place ids; coordinates come from places.json
       every route change is read back to the user and needs confirmation
  → TCP 127.0.0.1:21556 (protocol v2, one JSON object per line)
  → C# mod: deterministic execution only; updates the queue and issues driving tasks on the game's script thread
  → GTA V native AI driving
  → events and heartbeats flow back to the agent, which reports them and decides what to do next
```

## Design decisions

- **Constrained tool calling.** The LLM chooses one of five tools: `set_style`, `propose_route`, `ask_user`, `control` or `say`. `propose_route` always returns the *complete remaining trip*, so creating, appending, removing, replacing and inserting stops share one representation; the program diffs it against the live queue in the game.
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

## Roadmap

1. Re-run `agent.eval` to confirm the new-13 fix; tune the prompt for Qwen's failure modes (unstable tool-call format, picking a place instead of asking, dropping existing stops when editing).
2. Finish the 12-step Windows acceptance test; capture coordinates for common places.
3. Replace the mock game with replayed real logs so tests reflect real game behaviour.
4. Staged recovery when the car gets stuck (reverse, relax driving flags).
5. **Perception:** capture game frames and add a vision-language model so the agent can describe the scene and react to it, evaluated with task success rate, latency and decision consistency.

## Known issues

- While the agent holds its lock waiting for an ack, "stop" can be delayed by up to 3 seconds.
- When the queue contains map-selected stops (no place id), the trip can only be appended to or replaced, not reordered.
- **Connection leak on reconnect causes duplicated events (found 2026-12-01).** To reproduce, keep one `agent.cli` running while restarting `tools/mock_game.py` with `--mute-acks` and then another scenario: every game event is afterwards printed several times. Cause: in `agent/core.py`, `_reconnect_loop` calls `continue` when `get_state` gets no ack after connecting, without closing that connection or its event thread (measured under `--mute-acks`: open connections grow 1 → 2 → 3). When those stale connections drop, each one fires `disconnected` and starts its own reconnect loop. `--mute-acks` models a paused game or an open map, so this can happen in the real game too. Planned fix: close the stale client before retrying, ignore `disconnected` from clients that are no longer current, allow only one reconnect loop at a time, and add a regression test (no ack → disconnect → reconnect → each event received once).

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
