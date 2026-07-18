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

# Homely TCP Client Sub-System
clientsList = []  # List to hold all possible clients information
IPC_PATH = '/data/data/com.termux/files/home/homely/homelyIpc.sock'  # Path for the IPC socket

# Wake-up word Detector Sub-System
WorkerThreadLock = threading.Lock()  # Lock for synchronizing access to the microphone
wakeUpWordDetected = threading.Event()
NUM_WORKER_THREADS = 3
wakeUpWord = ["lama", "Lama"]  # Wake-up word to trigger the voice command detection
SILENCE_THRESHOLD = -45.0 # Decibels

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

            # Wait for access to mic
            with WorkerThreadLock:
                self.stopEvent.wait()  # Wait until the thread is allowed to run    
                # Record audio for 2 seconds
                print(f"{self.name}: ", end="")
                recordAudio(self.audioName, 2)

            # Check if audio file is silence
            if checkSilence(self.audioName) == True:
                continue

            # Check for wakeup word
            self.wakeUpWordDetected = wakeUpWordDetector(wakeUpWord, self.audioName)
            
            if self.wakeUpWordDetected:
                print(f"Wake-up word detected in thread: {self.name}")
                self.wakeUpWordDetectedEvent.set()  # Signal that the wake-up word has been detected       

    def pause(self):
        self.stopEvent.clear()
        print(f"Pausing wake-up word detection thread: {self.name}")

    def unpause(self):
        self.stopEvent.set()
        print(f"Starting wake-up word detection thread: {self.name}")


def has_all_keywords(recording: str, words: list[str]) -> bool:
    if not words:
        return False
    return all(
        re.search(r'\b' + re.escape(word) + r'\b', recording, re.IGNORECASE)
        for word in words
    )


def checkSilence(filename: str):
    # Load the audio file
    audio = AudioSegment.from_file(filename)
    
    # audio.dBFS returns the average loudness of the entire file
    print(f"Average loudness: {audio.dBFS:.2f} dBFS")
    
    if(audio.dBFS < SILENCE_THRESHOLD):
        return True
    
    return False


def recordAudio(filename: str, duration: int):
    print(f"Recording audio for {duration} seconds...")
    subprocess.run(["termux-microphone-record", "-f", filename, "-l", str(duration)])
    time.sleep(duration + 0.2)  # Wait for the recording to finish


def transcribeAudio(filename: str, duration: int = 5) -> str:
    print(f"Transcribing audio from {filename}...")
    subprocess.run(["whisper", filename, "--model", WHISPER_MODEL, "--no-paragraphs"], stderr=subprocess.DEVNULL) #tiny, tiny-q8_0, bas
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


def voiceCommand(audioName: str = "audioRecording.m4a") -> str:
    # Record audio for a short duration (e.g., 5 seconds)
    recordingTime = 5  # seconds
    recordAudio(audioName, recordingTime)

    # Call whisper to transcribe the audio
    transcriptFile = transcribeAudio(audioName)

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
    # Terminate the sendit.py process
    subprocess.run(["pkill", "-f", "sendit.py"])
    subprocess.run(["rm", "*.m4a"], shell=True)
    subprocess.run(["rm", "*.txt"], shell=True)
    print("sendit.py process terminated.")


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

        # If wakeup word found, parse audio file
        recordingText = voiceCommand()

        # Returns true if the voice command meets requirements to send instruction to 
        # a client via TCP
        validCommand = processRecordingText(recordingText)

        if validCommand == False:
            # Check if the LLM enable flag is set
            if f_enableLLM == True:
                # Send to LLM for processing if no valid command was found
                print("Sending to LLM for processing...")
                ExecOllama(recordingText)
            else:
                print("Invalid voice command!")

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