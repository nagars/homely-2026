import argparse
from asyncio import sleep
from dataclasses import dataclass
import os
import subprocess
import sys
import socket
import json
import re
import time

clientsList = []  # List to hold all possible clients information

@dataclass
class Commands:
    keys: list  # List of keys associated with the command
    command: str  # Command to be sent to the client

@dataclass
class Client:
    ip: str
    name: str
    commands: list[Commands]  # List of commands associated with the client


def has_all_keywords(recording: str, words: list[str]) -> bool:
    if not words:
        return False
    return all(
        re.search(r'\b' + re.escape(word) + r'\b', recording, re.IGNORECASE)
        for word in words
    )


# 1. Initialize the parser
parser = argparse.ArgumentParser()

# 2. Add arguments
parser.add_argument("Client_Json", type=str, help="Path to the JSON file containing client list and instructions")

# 3. Parse the arguments
args = parser.parse_args()

json_file = args.Client_Json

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

def wakeUpWord():
    # Define the wake-up word
    wake_up_word = "homely"

    # Record audio for a short duration (e.g., 3 seconds)
    recordingTime = 1  # seconds
    print(f"Recording audio for {recordingTime} seconds...")
    subprocess.run(["termux-microphone-record", "-f", "wakeUpWord.mp3", "-l", str(recordingTime)])
    time.sleep(recordingTime)  # Wait for x second to ensure the recording is complete

    # Call whisper to transcribe the audio
    print("Transcribing audio using Whisper...")
    subprocess.run(["whisper", "wakeUpWord.mp3", "--model", "tiny", "--no-paragraphs"])
    time.sleep(5)

    # Parse the transcribed text
    with open("wakeUpWord_TRANSCRIPT.txt", "r", encoding="utf-8") as f:
        recording = f.read().strip()
        print(f"Transcribed text: {recording}")

    if recording.lower() == wake_up_word:
        print("Wake-up word detected!")
        return True
    
    return False

def voiceCommand():
    # Record audio for a short duration (e.g., 5 seconds)
    recordingTime = 5  # seconds
    print(f"Recording audio for {recordingTime} seconds...")
    subprocess.run(["termux-microphone-record", "-f", "audioRecording.mp3", "-l", str(recordingTime)])
    time.sleep(recordingTime)  # Wait for x second to ensure the recording is complete

    # Call whisper to transcribe the audio
    print("Transcribing audio using Whisper...")
    subprocess.run(["whisper", "audioRecording.mp3", "--model", "tiny", "--no-paragraphs"])
    time.sleep(5)

    # Parse the transcribed text
    with open("audioRecording_TRANSCRIPT.txt", "r", encoding="utf-8") as f:
        recording = f.read().strip()
        print(f"Transcribed text: {recording}")
    
    return recording

def main():
    # Start the TCP server and network communication in a separate process
    process = subprocess.Popen([sys.executable, "sendit.py", str(json_file)])

    while True:
        
        # Check if the process is running
        if process.poll() is not None:
           print("sendit.py has stopped. Restarting...")
           process = subprocess.Popen([sys.executable, "sendit.py", str(json_file)])

        # delete the audio file if it exists
        if os.path.exists("wakeUpWord.mp3"):
            os.remove("wakeUpWord.mp3")
            print("Deleted existing wakeUpWord.mp3 file.")
        
        if os.path.exists("audioRecording.mp3"):
            os.remove("audioRecording.mp3")
            print("Deleted existing audioRecording.mp3 file.")
            
        # Wake up word detection
        if wakeUpWord() == False:
            print("Wake-up word not detected. Continuing to listen...")
            continue

        # If wakeup word found, parse audio file
        recording = voiceCommand()

        # Identify keysparse through every client and send instruction to valid clients
        allExist = False
        validClientFound = False
        for client in clientsList:
            print(f"Checking client: {client.name} ({client.ip}) with commands: {client.commands}")

            for commandKeyPair in client.commands:
                keys = commandKeyPair.keys if hasattr(commandKeyPair, "keys") else commandKeyPair.get("keys", [])
                command = commandKeyPair.command if hasattr(commandKeyPair, "command") else commandKeyPair.get("command", "")
                print(f"  Checking command: {keys} -> {command}")

                allExist = has_all_keywords(recording, keys)
                if allExist:
                    validClientFound = True
                    print(f"✅ Recognized client for this instruction: {client.name} ({client.ip})")
                    # Send to IP of client with command determined

        if validClientFound == False:
            print(f"❌ No recognized client for this instruction.")
            # Optionally, you can send a message back to the server or take other actions here



def shutDown():
    # Terminate the sendit.py process
    subprocess.run(["pkill", "INT", "-f", "sendit.py"])
    print("sendit.py process terminated.")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        shutDown()
        print("\n🛑 Stopping!")