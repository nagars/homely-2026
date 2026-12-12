#!/bin/bash

# Stop any existing PulseAudio instance
pulseaudio -k 2>/dev/null || true
sleep 1

# Start the pulse audio server and load the android hardware driver
pulseaudio --start --exit-idle-time=-1 
pactl load-module module-sles-source

# Explicitly select the microphone
pactl set-default-source OpenSL_ES_source
pactl set-source-mute OpenSL_ES_source 0

# Start homely
# stdbuf -o0: Disabled linux kernel buffer
# rec: Starts the audio recording
# -q: Stands for Quiet mode
# --buffer 32: Buffer size. This forces the system to send audio data almost instantly, ensuring ultra-low latency
# -c 1: Single channel (Mono)
# -r 16000: Sets the sample rate to 16,000 Hz (16 kHz).
# -b 16: Sets the bit depth to 16-bit depth per sample
# -e signed-integer: Encodes the audio data as signed integers 
# -t raw: Forces the output format to be raw PCM audio
# --: Tells rec to output the audio stream directly to stdout
# -|: Pipes data to python scrypt
# -dd: Reduce pipe buffer size
# -u: Unbuffered IO (stdin, stdout, stderr)
stdbuf -o0 rec -q --buffer 32  -c 1 -r 16000 -b 16 -e signed-integer -t raw - | dd bs=4k iflag=fullblock | python3 -u homely.py clients.json

