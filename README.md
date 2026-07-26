# homely
A offline smart home system that is designed to run on an old android phone. Think Alexa or Siri ...

### Features
- It passively listens by streaming Audio through the Microphone
- Waits for a wakeup word to activate
- Either sends the recording after activation to an LLM or as an instruction to a TCP server
- The python script is designed to run in Termux
- Tested on a Pixel 7

## To setup

### Termux
Install termux and termux-api

### Clone and setup submodules
~~~
git clone git@github.com:nagars/homely.git
git submodule update --init --recursive
chmod +x run.sh
~~~

### Install termux-whisper
~~~
cd homely/termux-whisper
chmod +x core/*.sh
./core/setup.sh
~~~

### Install whisper model
~~~
whisper
~~~
Set the following options:
- Manage Models -> **base**
- Global Preferences -> 1 -> **en**

Note: Install the model you intend to use. Adjust the model name in homely.py accordingly

### Install general packages
~~~
pkg update && pkg upgrade -y
apt install ffmpeg ollama pulseaudio sox python3
~~~

### Install python packages
~~~
pip install -r requirements.txt
~~~

## To run
~~~
./run.sh
~~~
