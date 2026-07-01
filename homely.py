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
class Client:
    ip: str
    name: str
    keys: list  # List of keys associated with the client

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
    clientsList.append(Client(
        ip=client["clientIP"],
        name=client["clientName"],
        keys=client.get("keys", [])  # Use an empty list if "keys" is not present
    ))
    print(f"Added client: {client['clientName']} with IP: {client['clientIP']}")


def main():
    # Start the TCP server and network communication in a separate process
    process = subprocess.Popen([sys.executable, "sendit.py", str(json_file)])

    while True:
        # Check if the process is running
        if process.poll() is not None:
            print("sendit.py has stopped. Restarting...")
            process = subprocess.Popen([sys.executable, "sendit.py", str(json_file)])

        # delete the audio file if it exists
        if os.path.exists("audioRecording.mp3"):
            os.remove("audioRecording.mp3")
            print("Deleted existing audioRecording.mp3 file.")

        # Record audio
        recordingTime = 5  # seconds
        print(f"Recording audio for {recordingTime} seconds...")
        subprocess.run(["termux-microphone-record", "-f", "audioRecording.mp3", "-l", str(recordingTime)])
        time.sleep(recordingTime)  # Wait for x second to ensure the recording is complete
        # Call whisper
        print("Transcribing audio using Whisper...")
        subprocess.run(["whisper", "audioRecording.mp3", "--model", "tiny"])
        time.sleep(5)

        # Parse audio file
        with open("audioRecording_TRANSCRIPT.txt", "r", encoding="utf-8") as f:
            recording = f.read()
            print(recording)

        # Identify keys
        for client in clientsList:
            all_exist = all(re.search(r'\b' + re.escape(word) + r'\b', recording) for word in client.keys)
            if all_exist:
                print(f"✅ Recognized client for this instruction: {client.name} ({client.ip})")
                # Send IP of client with command determined

                break

        # If keys are valid, send IP of client with command determined


def shutDown():
    # Terminate the sendit.py process
    subprocess.run(["pkill", "-f", "sendit.py"])
    print("sendit.py process terminated.")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        shutDown()
        print("\n🛑 Stopping!")