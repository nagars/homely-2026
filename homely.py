import argparse
from asyncio import sleep
from dataclasses import dataclass
from email.mime import text
import os
import subprocess
import sys
import socket
import json
import re
import time
import threading
import ollama
from pydub import AudioSegment
import queue
import io

# Homely TCP Client Sub-System
clientsList = []  # List to hold all possible clients information
IPC_PATH = '/data/data/com.termux/files/home/homely/homelyIpc.sock'  # Path for the IPC socket

# Wake-up word Detector Sub-System
WorkerThreadLock = threading.Lock()  # Lock for synchronizing access to the audio message queue
wakeUpWordDetected = threading.Event()
terminateWorkerThread = threading.Event()
NUM_WORKER_THREADS = 3
wakeUpWord = ["lama", "Lama"]  # Wake-up word to trigger the voice command detection
SILENCE_THRESHOLD = -45.0 # Decibels
audio_queue = queue.Queue()

# Audio streaming thread
AUDIO_SAMPLING_FREQ = 16000 # 16 Khz
pauseAudioStreamerThread = threading.Event()

# Whisper Audio Transcriber
WHISPER_MODEL = "base"

# LLM Model
LLM_MODEL = "gemma2:2b" #"qwen:1.8b"#"llama3.2:1b"

@dataclass
class Commands:
    keys: list  # List of keys associated with the command
    command: str  # Command to be sent to the client

@dataclass
class Client:
    ip: str
    name: str
    commands: list[Commands]  # List of commands associated with the client

class wakeUpWordDetectorThread(threading.Thread):
    def __init__(self, name: str, audioName: str, wakeUpWordDetectedSignal: threading.Event):
        super().__init__()
        self.audioName = audioName
        self.wakeUpWordDetected = False
        self.name = name
        self.wakeUpWordDetectedEvent = wakeUpWordDetectedSignal
        self.stopEvent = threading.Event()

    def run(self):
       
        # Delete the audio file if it exists
        if os.path.exists(self.audioName):
            os.remove(self.audioName)
            print(f"Deleted existing {self.audioName} file.")

        self.unpause()

        while True:

            # Delete the audio file if it exists
            if os.path.exists(self.audioName):
                os.remove(self.audioName)
                print(f"Deleted existing {self.audioName} file.")   

            # Script is being terminated
            if terminateWorkerThread.is_set():
                return

            # Wait for access to audio streamer queue
            with WorkerThreadLock:
                self.stopEvent.wait()  # Wait until the thread is allowed to run    
                # Pull chunk from message queue
                audioChunk = audio_queue.get()
                
            # Check if audio is not silent and save to file
            # Return flase if silent.
            if saveValidChunk(self.audioName, audioChunk, silenceCheck=True) == False:
                continue

            if not self.stopEvent.is_set():
                print("Pause request came in while saving audio file, catch here!")
                continue

            # Check for wakeup word
            self.wakeUpWordDetected = wakeUpWordDetector(wakeUpWord, self.audioName)
            
            if not self.stopEvent.is_set():
                print("Pause request came in while analysing the audio file, catch here!")
                continue
        
            if self.wakeUpWordDetected:
                print(f"Wake-up word detected in thread: {self.name}")
                self.wakeUpWordDetectedEvent.set()  # Signal that the wake-up word has been detected       

    def pause(self):
        self.stopEvent.clear()
        print(f"Pausing wake-up word detection thread: {self.name}")

    def unpause(self):
        self.stopEvent.set()
        print(f"Starting wake-up word detection thread: {self.name}")


def saveValidChunk(audioFileName, audioChunk, silenceCheck: bool = True):
    # Convert the raw byte chunk into a Pydub AudioSegment
    # Termux defaults: 16-bit (sample_width=2), Mono (channels=1)
    audio_segment = AudioSegment.from_raw(
        io.BytesIO(audioChunk),
        sample_width=2,
        frame_rate=AUDIO_SAMPLING_FREQ,
        channels=1
    )
    
    if silenceCheck == True:
        # Check if silent
        print(f"Average loudness: {audio_segment.dBFS:.2f} dBFS")
        if(audio_segment.dBFS < SILENCE_THRESHOLD):
            return False

    # Save the chunk to file .m4a
    audio_segment.export(audioFileName, format='ipod')        

    print(f'Saved audio chunk to file in thread: {audioFileName}')

    return True

def streamAudioWorker():

    recordingTime = 2       # Recording for each chunk

    print("\nlistening to stdin...", file=sys.stderr)    
    pauseAudioStreamerThread.set()

    try:
        while True:
            
            # Script is being terminated
            if terminateWorkerThread.is_set():
                return

            pauseAudioStreamerThread.wait()

            # Receive audio via stdin
            # Split into chunks
            # Audio is recorded at 16Khz (2 bytes per sample)
            # 1 Chunk = 2 sec = 2x2x16000 bytes
            
            # STDIN read 
            chunk = sys.stdin.buffer.read(recordingTime*2*AUDIO_SAMPLING_FREQ) #os.read(0, recordingTime*2*AUDIO_SAMPLING_FREQ)
            
            if not chunk:
                print("No audio steam...")
                continue
            
            # If the pause command came in while we wait for audio data, catch it here
            if not pauseAudioStreamerThread.is_set():
                print("Pause command came during audio stream read, discarding chunk.")
                continue

            # Put data in queue. If queue is full, this will block 
            audio_queue.put(chunk)

            print(f"Queue Count: {audio_queue.qsize()}")
            
    except Exception as e:
        print(f"[Producer] Error: {e}", file=sys.stderr)
    finally:
        pass
        # # Signal the consumer that no more data is coming
        # audio_queue.put(None)
        # print("[Producer] Thread stopped.", file=sys.stderr)

def flushAudioStreamQueue():
    # Flush the audio message queue
    try:
        while True:
            audio_queue.get_nowait()
    
    except queue.Empty:
        pass   

def pauseAudioStreamer():
    print("Stopping Audio Stream!")
    pauseAudioStreamerThread.clear()

def unpauseAudioStreamer():
    print("Restarting Audio Stream!")
    flushAudioStreamQueue()
    pauseAudioStreamerThread.set()

def has_all_keywords(recording: str, words: list[str]) -> bool:
    if not words:
        return False
    return all(
        re.search(r'\b' + re.escape(word) + r'\b', recording, re.IGNORECASE)
        for word in words
    )


def transcribeAudio(filename: str, duration: int = 5) -> str:
    print(f"Transcribing audio from {filename}...")
    subprocess.run(["whisper", filename, "--model", WHISPER_MODEL, "--no-paragraphs", "--no-subs", "--no-lrc"], stderr=subprocess.DEVNULL)
    transcript_file = f"{filename.split('.')[0]}_TRANSCRIPT.txt"
    if not os.path.exists(transcript_file):
        print(f"Error: {transcript_file} not found. Please check the transcription process.")
        return None
    return transcript_file


def wakeUpWordDetector(wakeUpWords: list[str] = ["Lama", "lama"], audioName: str = "wakeUpWord.m4a") -> bool:

    # Call whisper to transcribe the audio
    transcriptFile = transcribeAudio(audioName, 2)
    if transcriptFile is None:
        return False

    # Parse the transcribed text
    with open(transcriptFile, "r", encoding="utf-8") as f:
        recording = f.read().strip()
        print(f"Transcribed text: {recording}")

    # Find the wake up word
    for wakeUpWord in wakeUpWords:
        if re.search(fr"\b{wakeUpWord}\b", recording):
            print("Wake-up word detected!")
            return True

    print("Wake-up word not detected.")
    return False


def voiceCommand(audioFileName: str = "audioRecording.m4a") -> str:
    # Record audio for a short duration (e.g., 5 seconds)
    recordingTime = 5  # seconds

    audioChunk = sys.stdin.buffer.read(recordingTime*2*AUDIO_SAMPLING_FREQ)

    # Save audio chunk if not silent
    if saveValidChunk(audioFileName, audioChunk) == False: #, silenceCheck=False)
        return None

    # Call whisper to transcribe the audio
    transcriptFile = transcribeAudio(audioFileName)

    # Parse the transcribed text
    with open(transcriptFile, "r", encoding="utf-8") as f:
        recording = f.read().strip()
        print(f"Transcribed text: {recording}")
    
    return recording


def sendInstructionToClient(client_ip: str, command: str):
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.connect(IPC_PATH)
            message = f"{client_ip}:{command}"
            client.sendall(message.encode('utf-8'))
            print(f"[+] Sent to server: {message}")

    except FileNotFoundError:
        print(f"[!] Error: Server is not running or socket file missing at {IPC_PATH}")
    
    except ConnectionRefusedError:
        print("[!] Error: Connection refused by the server.")

    client.close()


def shutDown():

    terminateWorkerThread.set()

    # Terminate the sendit.py process
    subprocess.run(["pkill", "-f", "sendit.py"])
    print("sendit.py process terminated.")
    subprocess.run(["rm", "*.m4a"], shell=True)
    subprocess.run(["rm", "*.txt"], shell=True)
    
    print("[System] Stopping Termux microphone recording hardware...", file=sys.stderr)
    subprocess.run(
        ["termux-microphone-record", "-q"], 
        stdout=subprocess.DEVNULL, 
        stderr=subprocess.DEVNULL
    )


def processRecordingText(recording: str):
    
    # Identify keysparse through every client and send instruction to valid clients
    allExist = False                # Tracks if all keys words exist in the recording for any client
    validClientFound = False        # Checks if a client with the qpporpriate command keywords was found

    # Parse through every client and check if the command keywords exist in the recording
    for client in clientsList:
        print(f"Checking client: {client.name} ({client.ip}) with commands: {client.commands}")

        for commandKeyPair in client.commands:
            keys = commandKeyPair.keys if hasattr(commandKeyPair, "keys") else commandKeyPair.get("keys", [])
            command = commandKeyPair.command if hasattr(commandKeyPair, "command") else commandKeyPair.get("command", "")
            print(f"  Checking command: {keys} -> {command}")

            allExist = has_all_keywords(recording, keys)    # Check if all keywords exist in the recording for this command
            # If all required keywords are found, send the command to the client
            if allExist:
                validClientFound = True
                print(f"✅ Recognized client for this instruction: {client.name} ({client.ip})")
                # Send to IP of client with command determined
                sendInstructionToClient(client.ip, command)

    if validClientFound == False:
        print(f"❌ No recognized client for this instruction.")
        return  False

    return True  # Return True if a valid client was found and command sent

def ExecOllama(recordingText):

    messages = [
    {"role": "system", "content": "You are a helpful assistant. Do not ask any followup questions. Just answer this question."},
    {"role": "user", "content": f"Here is the text:\n\n{recordingText}"}
    #{"role": "assistant", "content": "I have read your text. What would you like to know about it?"}
    ]

    # Send the entire history to Ollama
    # num_ctx sets the context window which includes the prompt provided and generated output
    # num_predict sets the output size that can be generated
    print(f"Calling {LLM_MODEL}")
    response = ollama.chat(model=LLM_MODEL, messages=messages, stream=False, 
                           options={"num_predict": 256, "num_ctx": 512, 
                                    "num_thread": 4})
    print(response.message.content)

    subprocess.run(["termux-tts-speak", response.message.content])  


def main():

    #voice command audio file
    audioFile = "audioRecording.m4a"

    # Start the TCP server and network communication in a separate process
    process0 = subprocess.Popen([sys.executable, "sendit.py", str(json_file)])

    # Start Ollama server
    #subprocess.run(["ollama", "serve", "2> /dev/null"])
    process1 = subprocess.Popen(["ollama", "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # Release worker threads
    workers = [wakeUpWordDetectorThread(name=f"WakeUpWordDetectorThread-{i+1}", 
                                        audioName=f"wakeUpWord-{i+1}.m4a", 
                                        wakeUpWordDetectedSignal=wakeUpWordDetected)
                                        for i in range(NUM_WORKER_THREADS)] 
        
    for worker in workers:
        worker.start()

    audioStreamerThread = threading.Thread(target=streamAudioWorker)
    audioStreamerThread.start()

    while True:

        # Check if the process is running
        if process0.poll() is not None:
           print("sendit.py has stopped. Restarting...")
           process0 = subprocess.Popen([sys.executable, "sendit.py", str(json_file)])

        if process1.poll() is not None:
           print("Ollama LLM server has stopped. Restarting...")
           process1 = subprocess.Popen(["ollama", "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        # Wait until the wake-up word is detected
        wakeUpWordDetected.wait()  

        # Shut down worker threads to free up the microphone for voice command recording
        for worker in workers:
            worker.pause()

        # Delete the voice command audio file if it exists
        if os.path.exists(audioFile):
            os.remove(audioFile)
            print(f"Deleted existing {audioFile} file.")
        
        # Say yes! to notify user that wake-up word was detected
        subprocess.run(["termux-tts-speak", "Yes!"])     
        
        flushAudioStreamQueue()

        # If wakeup word found, parse audio file
        recordingText = voiceCommand()

        # If recording exists
        if recordingText != None:
            
            # Pause audioStreamer worker to prevent the queue from filling up while
            # the audio command is being processed
            pauseAudioStreamer()

            # Returns true if the voice command meets requirements to send instruction to 
            # a client via TCP
            validCommand = processRecordingText(recordingText)

            if validCommand == False:
                # Check if the LLM enable flag is set
                if not f_enableLLM == True:
                    # Send to LLM for processing if no valid command was found
                    print("Sending to LLM for processing...")
                    ExecOllama(recordingText)
                else:
                    print("Invalid voice command!")

            # Restart audio stream worker thread
            unpauseAudioStreamer()

        wakeUpWordDetected.clear()  # Reset the event for the next detection

        # Restart the worker threads
        for worker in workers:
            worker.unpause()

# 1. Initialize the parser
parser = argparse.ArgumentParser()

# 2. Add arguments
parser.add_argument("Client_Json", type=str, help="Path to the JSON file containing client list and instructions")
parser.add_argument("--noLLM", action="store_true")

# 3. Parse the arguments
args = parser.parse_args()

json_file = args.Client_Json
f_enableLLM = args.noLLM

# Open the JSON file and load the clients list
if os.path.exists(json_file):
    with open(json_file, 'r') as f:
        clientsJson = json.load(f)
        print(f"Loaded clients from {json_file}: {clientsList}")

# Fill the clients list with Client objects
for client in clientsJson:
    commands = []
    for command in client.get("dictionaryList", []):
        if isinstance(command, dict):
            commands.append(Commands(
                keys=command.get("keys", []),
                command=command.get("command", "")
            ))
        else:
            commands.append(command)

    clientsList.append(Client(
        ip=client["clientIP"],
        name=client["clientName"],
        commands=commands
    ))
    print(f"Added client: {client['clientName']} with IP: {client['clientIP']}")
    print(f"Commands for {client['clientName']}: {commands}")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        shutDown()
        print("\n🛑 Stopping!")