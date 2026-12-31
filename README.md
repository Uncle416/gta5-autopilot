# GTA5 AutoPilot

**Type "go to the airport, then the casino" in GTA V, and the car drives there by itself.**

English | [简体中文](README.zh-CN.md)

![Left: the chat window. The user types "go to the airport, then the casino", and the assistant repeats the route and asks for a yes. Right: the car drives along a coastal road at sunset.](docs/images/chat-and-drive.webp)

<sub>Left: the chat window, drawn outside the game. Right: the car driving itself, a real game picture.</sub>

## What is this?

Normally in GTA V you read the map and drive yourself. With this project you press F9, and a small chat window opens in the corner of the screen. Tell it where you want to go, as if you were texting a friend. It repeats the route, you say "ok", and the car sets off. If you change your mind on the way, just say so.

Three parts work together:

- **An AI language model** understands what you say, like a co-driver who speaks your language.
- **This project's program** checks the places, asks you to confirm, watches the trip, and helps when the car gets stuck.
- **The game's own driver** holds the steering wheel.

```mermaid
flowchart LR
    A["You type<br/>'go to the airport, then the casino'"] --> B["AI language model<br/>understands where you want to go"]
    B --> C["Assistant<br/>checks the places, asks you to confirm"]
    C --> D["Game plugin<br/>hands the trip to the game"]
    D --> E["The game's own driver<br/>drives"]
    E -- "arrived, or stuck" --> C
```

## What you can say

English and Chinese both work, and there are no fixed commands to learn.

| You say | What happens |
| --- | --- |
| go to the airport, then the casino | It repeats the route and leaves once you confirm. It waits a few seconds at each stop, then goes on |
| add the observatory at the end | It changes the trip and asks you to confirm again |
| skip this stop | It goes straight to the next one |
| drive faster / take it easy | It changes the driving style |
| stop up ahead | It pulls over and keeps the trip. Say "continue" to go on |
| drive the whole map | It explores stop after stop, new places first |
| is there a car in front of us? | It looks at the game screen, then answers (turn vision on first) |
| stop | It ends the trip |

If a place is unclear, such as "go to the hospital", it asks which one you mean instead of guessing.

## How well does it work?

All of this comes from the real game:

- **It can drive for hours.** With the car made invincible for testing, the longest drive lasted 3 hours 19 minutes, covered about 110 km and reached 19 places. On that drive the car went in circles for more than half an hour until a person skipped the stop. It now notices this and moves on by itself.
- **It knows 81 places.** The car has been to every one of them, and their positions were checked.
- **It can tell a red light or a queue from being stuck.** When it really is stuck, it tries again. If that fails, it puts the car back on the road and goes to the next stop.
- **It understands part of what is on the screen.** On 120 game pictures it had never seen, it scored 97% on "is there a car within 30 metres ahead?". Guessing would score 50%. The right answers come from the game's own data, so nobody has to label pictures:

![A game picture at a red light. Is there a car within 30 m ahead in our lane? Game data: no. Smaller model: yes, 10 to 30 m ahead. Larger model: only one farther than 30 m.](docs/images/vision-test.webp)

<sub>The same picture, shown to two vision models. The smaller one misjudged the distance. The assistant uses the larger one.</sub>

## What it cannot do

- **It does not steer.** The game's own driver does, so the car sometimes takes a long way round or drives in circles.
- **It sometimes needs your help.** For example, it cannot always back away from a post it has driven against.
- **Looking at the screen is only for answering questions and making suggestions,** not for driving.
- **Story Mode only.** GTA Online and FiveM are not supported.

## Installation

**You need:**

- A Windows PC with GTA V **Enhanced** (tested with the Epic Games version, not with Steam)
- A key for an AI service, DeepSeek or Qwen. One is enough. Both charge by use. It also runs without a key, but then it only understands simple sentences such as "go to the airport, then the casino"

| Key | Where to get it | What to enter in `GTA5AutoPilot.ini` |
| --- | --- | --- |
| DeepSeek | [DeepSeek Platform](https://platform.deepseek.com/api_keys) | the key as `DeepSeekKey` |
| Qwen, Alibaba Cloud international | [Model Studio, Singapore](https://modelstudio.console.alibabacloud.com/ap-southeast-1/settings/api-key) | the key as `QwenKey`, and leave `QwenRegion` at `singapore` |
| Qwen, Alibaba Cloud in mainland China | [Bailian console](https://bailian.console.aliyun.com/): choose the Beijing region at the top right, then open the API Key page | the key as `QwenKey`, and set `QwenRegion` to `beijing` |

Copy the key at once, because it is shown in full only once. For Qwen, use a pay-as-you-go key, which starts with `sk-`. Keys from a subscription plan start with `sk-sp-` and do not work here. Questions about the screen need a Qwen key.

You do not have to install Python. It comes with the download.

**Steps:**

1. Install the two tools that let GTA V load plugins: [Script Hook V](https://www.dev-c.com/gtav/scripthookv/) and [Script Hook V .NET Enhanced v3](https://github.com/Chiheb-Bacha/ScriptHookVDotNetEnhanced/releases). If you use other script mods, you probably have them already.
2. Download `GTA5AutoPilot-v2.0.1.zip` from the [download page](https://github.com/Uncle416/gta5-autopilot/releases). Right-click it, tick "Unblock" under Properties if it is there, and unpack it.
3. Close the game, then drag the two folders `scripts` and `GTA5AutoPilot` into your game folder.
4. Open `scripts\GTA5AutoPilot.ini` in the game folder with Notepad, paste your key after `DeepSeekKey =`, and save. You do this only once.
5. Start the game in Story Mode, and turn off pausing when the window loses focus in the settings. The assistant starts by itself in the background.
6. Get into a car, press F9, type "go to the casino", then "ok".

To let it look at the game screen, enter a Qwen key as `QwenKey` in the same file and set `Vision` to `true`. It is off unless you turn it on. See [docs/VISION.md](docs/VISION.md) (Chinese).

## Keys

**F9 opens the chat window and F11 stops the car.** Those two are all you need, because everything else can be typed into the chat window. The number pad has more keys, with Num Lock on:

| Key | What it does |
| --- | --- |
| F9, or 6 on the number pad | Open the chat window |
| F11, or 2 on the number pad | Stop at once and end the trip |
| 0 | Turn the autopilot on or off, for example to drive yourself for a while |
| 4 / 5 | Drive more calmly / more boldly, four levels |
| Decimal point | Emergency stop |

If another mod uses F9 or F11, choose other keys under `[Keys]` in `GTA5AutoPilot.ini` in the `scripts` folder. While you are typing in the chat window, press Esc before you use the other keys.

You and the car can be hurt, and the police chase you as usual. For long test drives nobody watches, you can say "turn on protection", which lasts until you close the game, or set it for good in `GTA5AutoPilot.ini` in the `scripts` folder. While the autopilot is driving, you and the car then take no damage, nobody can pull you out and the police leave you alone.

## Where your data goes

- What you type and the current trip are sent to the AI service you chose, so that it can understand you.
- Game pictures, 1 to 4 at a time, are sent to Qwen only if you turn vision on, and only when it needs to look at the screen. The positions and speeds of nearby cars and people in the game may go with them.
- With the download, your key is stored as plain text in `GTA5AutoPilot.ini` on your computer, so do not pass that file on. If you run the source code with `Start-*.cmd`, the keys you type in are not stored.
- Chat logs and saved pictures stay on your own computer.

## Read more

| Document | For whom |
| --- | --- |
| [Technical overview](docs/TECHNICAL.md) | How it is built and tested, with all the measurements |
| [Picture mode and its evaluation](docs/VISION.md) (Chinese) | How the game's own data is used to mark the AI's answers |
| [Automatic tests and long drives](docs/AUTOTEST.md) (Chinese) | How a program does the repetitive testing instead of a person |
| [Checking the places](docs/PLACES.md) (Chinese) | How the 81 places were verified |

The code is free to use under the [MIT License](LICENSE). The download also contains Python, Newtonsoft.Json and windows-capture. These are open-source software by others, each under [its own licence](packaging/THIRD-PARTY.txt).

This is a personal project and is not affiliated with Rockstar Games.
