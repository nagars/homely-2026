# Homely

**An offline, voice-controlled smart home assistant for Android.**

Homely turns an old Android phone into a local smart home hub using Termux, Whisper, and Ollama. It continuously listens for a wake-up word, transcribes spoken commands, and either controls devices on the local network or answers questions using a locally hosted language model.

Inspired by assistants such as Alexa and Siri, Homely is designed to operate without cloud-based speech recognition or inference once its dependencies and models have been installed.

Originally tested on a Google Pixel 7.

## Features

- Continuous microphone streaming with wake-up word detection.
- Local speech-to-text transcription using Whisper.
- Local question answering using Ollama and Gemma 2.
- Spoken responses using Android text-to-speech through Termux:API.
- Configurable keyword-based smart home commands.
- TCP communication with network-connected devices, such as ESP32-based clients.
- Asynchronous network routing and multithreaded audio processing.
- Optional disabling of the LLM fallback for device-control-only operation.

## Architecture

```mermaid
flowchart TD
    A[Android microphone] --> B[PulseAudio / SoX]
    B --> C[Raw PCM audio stream]
    C --> D[homely.py: Audio queue]
    D --> E[Wake-up word detection]
    E --> F[Voice command capture]
    F --> G[Whisper transcription]
    G --> H{Configured keywords match?}
    H -->|Yes| I[Unix domain socket]
    I --> J[sendit.py: TCP router]
    J --> K[Smart home clients]
    H -->|No, LLM enabled| L[Ollama / Gemma 2]
    H -->|No, LLM disabled| M[Invalid command response]
    L --> N[Termux text-to-speech]
    M --> N
```

### How it works

1. `run.sh` configures PulseAudio and streams microphone audio using SoX.
2. An audio streaming thread in `homely.py` reads raw PCM audio from standard input and places it in a shared queue.
3. Three wake-up detection workers consume audio in two-second recordings, discard silent recordings, and use Whisper to detect the wake-up word.
4. When a wake-up word is detected, Homely pauses the detection workers, responds with **"Yes!"**, flushes the audio queue, and captures a five-second voice command.
5. The transcribed text is compared against the command dictionary in `clients.json`.
6. Matching commands are forwarded to `sendit.py` through a Unix domain socket. The TCP router forwards them to connected devices.
7. If no command matches, Homely sends the transcription to Ollama by default and reads its response aloud. Running homely with `--noLLM`, it instead reports an invalid command.
8. The audio queue is cleared and wake-up detection resumes.

## Repository structure

```text
homely-2026/
├── termux-whisper          # Whisper Sub-Module ported to Termux
├── esp32_client_example    # Example code for client device
├── homely/
    ├── homely.py          # Voice assistant and command processing
    ├── sendit.py          # Asynchronous TCP and IPC server
    ├── clients.json       # Device addresses and command dictionaries
    ├── run.sh             # Microphone streaming and application launcher
├── requirements.txt   # Python dependencies
└── README.md          # Project documentation
```



## Getting started

### Prerequisites

- Android phone with a working microphone.
- Termux and its companion Termux:API app, with microphone permissions granted as needed.
- Local Wi-Fi network for communicating with smart home devices.
- Sufficient storage and memory for Whisper and the Ollama model.
- An installed Android text-to-speech engine.

An internet connection is needed for initial package and model downloads. Device communication requires a local network, not an internet connection. Fully offline spoken responses also depend on using an offline-capable Android text-to-speech voice.

### 1. Install Termux packages

On your phone, open Termux and run:

```bash
pkg update && pkg upgrade -y
pkg install git python ffmpeg ollama pulseaudio sox termux-api coreutils procps
```

### 2. Clone the repository

```bash
cd ~
git clone https://github.com/nagars/homely-2026.git
cd homely-2026
git submodule update --init --recursive
cd homely
chmod +x run.sh
```

### 3. Install termux-whisper

From the repository root, following the original project's submodule setup:

```bash
cd ~/homely-2026
cd termux-whisper
chmod +x core/*.sh
./core/setup.sh
```

Launch Whisper to configure it:

```bash
whisper
```

Select the following options:

- **Manage Models:** `base`
- **Global Preferences:** option `1`, then `en`

Return to the Homely directory when finished:

```bash
cd ~/homely-2026
```

The selected Whisper model must match `WHISPER_MODEL` in `homely.py`. The default is `base`.

### 4. Install Python dependencies

```bash
python -m pip install -r requirements.txt
```

| Package | Purpose |
| --- | --- |
| `ollama` | Python interface to the Ollama server |
| `pydub` | Audio processing, loudness detection, and export |
| `audioop-lts` | Audio operation compatibility for newer Python versions |

### 5. Download the local LLM

Start Ollama in a Termux session:

```bash
ollama serve > /dev/null 2>&1 &
```

From a second session, download the default model:

```bash
ollama pull gemma2:2b
```

Once the download is complete, stop the manually started server with `Ctrl+C` in the first session. Homely starts its own Ollama server when launched.

To use another installed model, change `LLM_MODEL` in `homely.py`.

### 6. Configure smart home devices

Edit `clients.json` to match the IP addresses of your devices. Configure each device to connect to the Android phone's IP address on TCP port `8080`.

Static IP addresses or DHCP reservations are recommended for both the phone and client devices.

### 7. Start Homely

```bash
cd ~/homely-2026/homely
./run.sh
```

Say **"Lama"**, wait for Homely to respond with "Yes!", and then speak your command.

Press `Ctrl+C` to stop the assistant.

## Example voice commands

The supplied `clients.json` contains the following example devices and command mappings:

| Device | Example IP | Spoken command | Command sent |
| --- | --- | --- | --- |
| Reading Light | `192.168.0.120` | Turn on the reading light | `0x0A` |
| Reading Light | `192.168.0.120` | Turn off the reading light | `0x0B` |
| Curtain | `192.168.0.121` | Open the curtain | `0x0A` |
| Curtain | `192.168.0.121` | Draw the curtain | `0x0A` |
| Curtain | `192.168.0.121` | Close the curtain | `0x0B` |
| Light | `192.168.0.122` | Turn on the lamp | `0x0A` |
| Light | `192.168.0.122` | Turn off the lamp | `0x0B` |

Homely matches all configured keywords as whole words, ignoring capitalization and word order. It does not require the exact example sentence. Multiple matching entries can result in multiple commands being sent.

For questions unrelated to configured devices, the default fallback is the local LLM. For example, say "Lama", wait for the acknowledgment, and ask "What is the capital of Sweden?"

## Configuration

### Adding a device

Add another object to the JSON array in `clients.json`. For example:

```json
{
  "clientIP": "192.168.0.123",
  "clientName": "Desk Light",
  "dictionaryList": [
    {
      "keys": ["on", "desk", "light"],
      "command": "0x0A"
    },
    {
      "keys": ["off", "desk", "light"],
      "command": "0x0B"
    }
  ]
}
```

| Field | Description |
| --- | --- |
| `clientIP` | IP address used to identify a connecting device |
| `clientName` | Human-readable device name |
| `dictionaryList` | List of available voice commands |
| `keys` | All words that must appear in the transcription |
| `command` | Command string forwarded to the device |

Command values are defined by the device firmware. Homely sends them as text rather than converting hexadecimal strings into binary bytes.

Avoid overlapping or contradictory keyword combinations: the current implementation evaluates every configured entry and does not resolve conflicting matches.

### Audio and model settings

The following settings can be changed in `homely.py`:

| Setting | Default | Description |
| --- | --- | --- |
| `wakeUpWord` | `["lama", "Lama", "lamma", "Lamma", "Lammar", "Lamar"]` | Accepted wake-up word transcriptions |
| `NUM_WORKER_THREADS` | `3` | Wake-up detection workers |
| `SILENCE_THRESHOLD` | `-40.0` dBFS | Silent audio threshold |
| `WHISPER_MODEL` | `base` | Speech recognition model |
| `LLM_MODEL` | `gemma2:2b` | Ollama model |

One may notice that the wakeup words sounds quite similar. Sometimes, whisper fails to translate accurately. This way, even if "lama" is not transcribed correctly, it will still work.

Additional audio settings:

| Parameter | Default |
| --- | --- |
| Channels | Mono |
| Sample format | Signed 16-bit PCM |
| Stream chunk duration | 0.5 seconds |
| Audio queue flush threshold | More than 4 chunks |
| Wake-up recording duration | 2 seconds |
| Voice command recording duration | 5 seconds |

The sampling frequency in `run.sh` must match `AUDIO_SAMPLING_FREQ`.

### Disabling LLM responses


To disable fallback responses, change the final Python invocation in `run.sh` to:

```bash
 | python3 -u homely.py clients.json --noLLM
```

The flag disables LLM responses.

## Network communication

`sendit.py` runs an asynchronous TCP server using Python's `asyncio` library and manages active client connections.

- **Default TCP port:** `8080`
- **Default bind address:** IP of the `wlan0` interface, falling back to `0.0.0.0` if it cannot be determined.
- **Client identification:** Source IP address checked against `clients.json`.
- **TCP command format:** UTF-8 text terminated by a newline.

The connected reading light then receives the text `0x0A\n`.

### Client requirements

A compatible microcontroller or other networked client should connect to the phone's TCP server, maintain its connection, parse newline-delimited command strings, and implement the appropriate action for each command. The device firmware is responsible for controlling the actual hardware.

### Running the TCP router independently

For network debugging, you can run the router separately instead of launching the full assistant:

```bash
python3 sendit.py clients.json
```

To override the bind address or port:

```bash
python3 sendit.py -i 192.168.0.100 -p 8080 clients.json
```

Replace the example bind address with an address belonging to the phone.

## Troubleshooting

| Problem | Suggested check |
| --- | --- |
| No microphone input | Verify Android permissions and that PulseAudio's `OpenSL_ES_source` is available. |
| Wake-up word is not detected | Check Whisper's model and language settings, audio levels, and accepted wake-up word variants. |
| Whisper fails to transcribe | Check that `whisper` is on the executable path and supports the options used in `transcribeAudio()`. |
| No spoken response | Test `termux-tts-speak "Hello"` and verify the Android TTS engine is configured. |
| Ollama does not respond | Check that Ollama is installed, the server is available, and `gemma2:2b` has been downloaded. |
| IPC socket is missing | Check that `sendit.py` started successfully and that both scripts use the same valid absolute `IPC_PATH`. |
| `cleanup_socket` is not accepted | Use Python 3.13 or newer, which supports the `asyncio.start_unix_server()` keyword used here. |
| Client is rejected | Confirm its actual source IP matches a `clientIP` entry. |
| Device does not respond | Confirm it is connected to the TCP server and understands newline-delimited command strings. |


## Current limitations

- Wake-up detection uses Whisper transcription on short audio recordings rather than a dedicated wake-word recognition model.
- Voice commands use fixed recording windows and keyword matching, not full natural-language intent recognition.
- TCP communication has no application-level encryption or authentication beyond IP address checking. Use Homely on a trusted local network and do not expose its TCP port to the public internet.
- The socket path is hardcoded to the default Termux installation directory and repository location.
- Runtime performance depends on the phone and selected speech and language models.

## Technology stack

| Component | Technology |
| --- | --- |
| Host platform | Android / Termux |
| Application | Python |
| Microphone capture | PulseAudio / SoX |
| Audio processing | Pydub / FFmpeg |
| Speech recognition | Whisper |
| Local language model | Ollama / Gemma 2 |
| Text-to-speech | Termux:API / Android TTS |
| Networking | TCP / asyncio |
| Inter-process communication | Unix domain sockets |
| Device configuration | JSON |
