# homely
Smart home system to run on an old android phone


# To setup
apt install pulseaudio sox

# To run

// Start the pulse audio server and load the android hardware driver
pulseaudio --start --exit-idle-time=-1
pactl load-module module-sles-source

rec -q -c 1 -r 16000 -b 16 -e signed-integer -t raw - | python3 -u homely.py clients.json
-q: Quiet mode (hides the progress bar so it does not corrupt the audio data stream).
-c 1: Records a single channel (mono).
-r 16000: Sets the sampling rate to 16,000 Hz (standard for voice processing).
-b 16: Sets the sample size to 16-bit.
-e signed-integer: Encodes the audio as signed integers.
-t raw -: Tells SoX to output raw PCM data directly to - (stdout).
