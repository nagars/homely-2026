import argparse
from dataclasses import dataclass
import os
import subprocess
import sys
import socket
import json
import re
import threading
import ollama
from pydub import AudioSegment
import queue
import io
import glob
import time

# Homely TCP Client Sub-System
clientsList = []  # List to hold all possible clients information
IPC_PATH = '/data/data/com.termux/files/home/homely/homelyIpc.sock'  # Path for the IPC socket

NUM_WORKER_THREADS = 3
# Say Lama to wake up the system
wakeUpWord = ["lama", "Lama", "lamma", "Lamma", "Lammar", "Lamar"]  # Wake-up word to trigger the voice command detection
SILENCE_THRESHOLD = -45.0 # Decibels
wakeUpWorkers = []      # List of worker thread to catch the wake up word

# Audio streaming thread
AUDIO_SAMPLING_FREQ = 16000 # 16 Khz
audioStreamerWorker = None  # Audio streamer thread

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

# Create a global lock
print_lock = threading.Lock()

def safe_print(*args, **kwargs):
    with print_lock:
        print(*args, **kwargs)

class streamAudioWorkerThread(threading.Thread):

    def __init__(self, chunkSizeSec: int = 2, audioQueueLimit: int = 3):
        super().__init__()
        self.terminateAudioStreamer = threading.Event()     # Event signal to terminate thread
        self.pauseAudioStreamerEvent = threading.Event()    # Event signal to pause thread
        self.recordingTime = chunkSizeSec                   # Time in sec each chunk represents
        self.audioQueueLimit = audioQueueLimit              # Limit queue messages
        self.audioQueue = queue.Queue()                     # Queue to put audio chunks on

    def run(self):
        safe_print("\n[Audio Streamer]: listening to stdin...", file=sys.stderr)    
        self.unpause()

        try:
            while True:
                
                # Script is being terminated
                if self.terminateAudioStreamer.is_set():
                    return

                # Thread was paused
                self.pauseAudioStreamerEvent.wait()

                # Receive audio via stdin
                # Split into chunks
                # Audio is recorded at 16Khz (2 bytes per sample)
                # 1 sec = 2x16000 bytes
                
                # STDIN read audio being streamed by sister process
                chunk = sys.stdin.buffer.read(self.recordingTime*2*AUDIO_SAMPLING_FREQ)

                if not chunk:
                    safe_print("[Audio Streamer]: No audio stream...")
                    continue
                
                # If the pause command came in while we are waiting for audio data
                if not self.pauseAudioStreamerEvent.is_set():
                    safe_print("[Audio Streamer]: Pause command came during audio stream read, discarding chunk!")
                    continue

                # Put data in queue. If queue is full, this will block 
                self.audioQueue.put(chunk)

                queueCount = self.audioQueue.qsize()
                safe_print(f"[Audio Streamer]: Queue Count: {queueCount}")

                # Flush buffer if queue has reached upper limit
                if(queueCount > self.audioQueueLimit):
                    self.flushStdinBuffer()
                    self.flushAudioStreamQueue()
                
        except Exception as e:
            safe_print(f"[Audio Streamer] Error: {e}", file=sys.stderr)


    def getAudioChunk(self):
        # Return a tuple of the chuck and the time in sec it represents
        return (self.audioQueue.get(), self.recordingTime)

    def flushStdinBuffer(self):
        # Disable blocking mode of stdin
        os.set_blocking(sys.stdin.fileno(), False)
        safe_print("[Audio Streamer]: Flushing Audio Stream STDIN Buffer!")
        try:
            while True:
                # Read and throw away chunks until the OS pipe buffer is empty
                staleData = sys.stdin.buffer.read(4096)
                if not staleData:
                    break
        except BlockingIOError:
            pass
        finally:
            # Restore blocking mode
            os.set_blocking(sys.stdin.fileno(), True)

    def flushAudioStreamQueue(self):
        # Flush the audio message queue
        safe_print("[Audio Streamer]: Flushing Audio Stream Queue!")
        try:
            while True:
                self.audioQueue.get_nowait()
        except queue.Empty:
            pass   

    def pause(self):
        safe_print("[Audio Streamer]: Pausing Audio Stream!")
        self.pauseAudioStreamerEvent.clear()

    def unpause(self):
        safe_print("[Audio Streamer]: Starting Audio Stream!")
        # Linux kernel pipe buffer, sox buffer and stdin buffer
        # are still filling when this thread is paused.
        # We disable the kernel buffer, reduced the sox buffer significantly
        # and clear the stdin buffer here to avoid stale audio
        self.flushStdinBuffer()
        self.flushAudioStreamQueue()
        self.pauseAudioStreamerEvent.set()

    def terminate(self):
        safe_print("[Audio Streamer]: Terminating Audio Stream!")
        self.terminateAudioStreamer.set()


class wakeUpWordDetectorThread(threading.Thread):
    def __init__(self, name: str, audioName: str, 
                 wakeUpWordDetectedSignal: threading.Event, 
                 workerThreadSyncLock: threading.Lock,
                 audioStreamer: streamAudioWorkerThread):
        
        super().__init__()
        self.audioName = audioName          # Name of audio file to save chuck as
        self.wakeUpWordDetected = False     
        self.name = name
        self.wakeUpWordDetectedEvent = wakeUpWordDetectedSignal # Signal to all threads
        self.workerThreadLock = workerThreadSyncLock    # Synchronization lock for audio queue
        self.audioStreamer = audioStreamer              # Class handling incoming audio stream

        self.pauseWorkerEvent = threading.Event()       # Event signal to pause thread
        self.terminateWorkerEvent = threading.Event()   # Event signal to terminate thread

    def run(self):
       
        # # Delete the audio file if it exists
        # if os.path.exists(self.audioName):
        #     os.remove(self.audioName)
        #     safe_print(f"[{self.name}]: Deleted existing {self.audioName} file.")

        self.unpause()

        while True:

            # Delete the audio file if it exists
            if os.path.exists(self.audioName):
                os.remove(self.audioName)
                safe_print(f"[{self.name}]: Deleted existing {self.audioName} file.")   

            # Script is being terminated
            if self.terminateWorkerEvent.is_set():
                return

            # Wait for access to audio streamer queue
            with self.workerThreadLock:
                self.pauseWorkerEvent.wait()  # Wait until the thread is allowed to run    
                # Pull chunk from message queue
                audioChunk = self.audioStreamer.getAudioChunk()[0]
                
            # Check if audio is not silent and save to file
            # Return false if silent.
            if saveValidChunk(self.audioName, audioChunk, silenceCheck=True) == False:
                safe_print(f"[{self.name}]: Audio chunk is silent. Discarding!")
                continue

            # Pause thread event occurred
            if not self.pauseWorkerEvent.is_set():
                safe_print(f"[{self.name}]: Pause request came in while saving chunk to audio file, Discarding chunk!")
                continue

            # Check for wakeup word
            self.wakeUpWordDetected = wakeUpWordDetector(wakeUpWord, self.audioName)
        
            if self.wakeUpWordDetected:
                safe_print(f"[{self.name}]: Wake-up word detected! ")
                self.wakeUpWordDetectedEvent.set()  # Signal that the wake-up word has been detected       

    def pause(self):
        self.pauseWorkerEvent.clear()
        safe_print(f"[{self.name}]: Pausing Thread")

    def unpause(self):
        self.pauseWorkerEvent.set()
        safe_print(f"\n[{self.name}]: Starting Thread")

    def terminate(self):
        self.terminateWorkerEvent.set()
        safe_print(f"[{self.name}]: Terminating Thread")


def has_all_keywords(recording: str, words: list[str]) -> bool:
    if not words:
        return False
    return all(
        re.search(r'\b' + re.escape(word) + r'\b', recording, re.IGNORECASE)
        for word in words
    )


def saveValidChunk(audioFileName: str, audioChunk, silenceCheck: bool = True):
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
        safe_print(f"Average loudness: {audio_segment.dBFS:.2f} dBFS")
        if(audio_segment.dBFS < SILENCE_THRESHOLD):
            return False

    # Save the chunk to file .m4a
    audio_segment.export(audioFileName, format='ipod')        

    safe_print(f'Saved audio chunk to file in thread: {audioFileName}')

    return True

def transcribeAudio(filename: str, duration: int = 5) -> str:
    safe_print(f"Transcribing audio from {filename}...")
    subprocess.run(["whisper", filename, "--model", WHISPER_MODEL, "--no-paragraphs", "--no-subs", "--no-lrc"], stderr=subprocess.DEVNULL)
    transcript_file = f"{filename.split('.')[0]}_TRANSCRIPT.txt"
    if not os.path.exists(transcript_file):
        safe_print(f"Error: {transcript_file} not found. Please check the transcription process.")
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
        safe_print(f"Transcribed text: {recording}")

    # Find the wake up word
    for wakeUpWord in wakeUpWords:
        if re.search(fr"\b{wakeUpWord}\b", recording):
            safe_print("Wake-up word detected!")
            return True

    safe_print("Wake-up word not detected.")
    return False


def voiceCommand(audioStreamer: streamAudioWorkerThread, audioFileName: str = "audioRecording.m4a") -> str:
    # Record audio for a short duration (e.g., 5 seconds)
    recordingTime = 5  # seconds
    audioRecording = bytearray()

    audioChunk, chunkTimeSec = audioStreamer.getAudioChunk()

    # Determine number of chunks needed based on recording time required and 
    # recording time of each chunk
    numChunksNeeded = recordingTime // chunkTimeSec + (recordingTime % chunkTimeSec > 0)
    safe_print(f"[Voice Command] Recording Duration: {recordingTime} sec, Number of Chunks: {numChunksNeeded}")

    audioRecording.extend(audioChunk)
    numChunksNeeded-= 1

    # Keep collecting audio chunks
    while not numChunksNeeded == 0:
        audioRecording.extend(audioStreamer.getAudioChunk()[0])
        numChunksNeeded-= 1

    # Save audio if not silent
    if saveValidChunk(audioFileName, audioChunk) == False:
        return None

    # Call whisper to transcribe the audio
    transcriptFile = transcribeAudio(audioFileName)

    # Parse the transcribed text
    with open(transcriptFile, "r", encoding="utf-8") as f:
        recording = f.read().strip()
        safe_print(f"[Voice Command] Transcribed text: {recording}")
    
    return recording


def sendInstructionToClient(client_ip: str, command: str):
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.connect(IPC_PATH)
            message = f"{client_ip}:{command}"
            client.sendall(message.encode('utf-8'))
            safe_print(f"[+] Sent to server: {message}")

    except FileNotFoundError:
        safe_print(f"[!] Error: Server is not running or socket file missing at {IPC_PATH}")
    
    except ConnectionRefusedError:
        safe_print("[!] Error: Connection refused by the server.")

    client.close()


def shutDown():

    # Terminate all worker threads
    try:
        audioStreamerWorker.terminate()
    except Exception as e:
        safe_print(f"Error terminating audio streamer: {e}", file=sys.stderr)

    # Force close audio stream
    try:
        sys.stdin.close()
    except Exception:
        pass

    for worker in wakeUpWorkers:
        try:
            worker.terminate()
        except Exception as e:
            safe_print(f"Error terminating worker: {e}", file=sys.stderr)

    # Terminate the sendit.py process
    subprocess.run(["pkill", "-f", "sendit.py"])

    # Delete transcript files
    txt_files = glob.glob("*.txt")
    for file in txt_files:
        os.remove(file)

    # Delete audio files
    m4a_files = glob.glob("*.m4a")
    for file in m4a_files:
        os.remove(file)


def processRecordingText(recording: str):
    
    # Identify keysparse through every client and send instruction to valid clients
    allExist = False                # Tracks if all keys words exist in the recording for any client
    validClientFound = False        # Checks if a client with the qpporpriate command keywords was found

    # Parse through every client and check if the command keywords exist in the recording
    for client in clientsList:
        safe_print(f"Checking client: {client.name} ({client.ip}) with commands: {client.commands}")

        for commandKeyPair in client.commands:
            keys = commandKeyPair.keys if hasattr(commandKeyPair, "keys") else commandKeyPair.get("keys", [])
            command = commandKeyPair.command if hasattr(commandKeyPair, "command") else commandKeyPair.get("command", "")
            safe_print(f"  Checking command: {keys} -> {command}")

            allExist = has_all_keywords(recording, keys)    # Check if all keywords exist in the recording for this command
            # If all required keywords are found, send the command to the client
            if allExist:
                validClientFound = True
                safe_print(f"✅ Recognized client for this instruction: {client.name} ({client.ip})")
                # Send to IP of client with command determined
                sendInstructionToClient(client.ip, command)

    if validClientFound == False:
        safe_print(f"❌ No recognized client for this instruction.")
        return  False

    return True  # Return True if a valid client was found and command sent


def ExecOllama(recordingText: str):

    messages = [
    {"role": "system", "content": "You are a helpful assistant. Do not ask any followup questions. Just answer this question."},
    {"role": "user", "content": f"Here is the text:\n\n{recordingText}"}
    #{"role": "assistant", "content": "I have read your text. What would you like to know about it?"}
    ]

    # Send the entire history to Ollama
    # num_ctx sets the context window which includes the prompt provided and generated output
    # num_predict sets the output size that can be generated
    safe_print(f"Calling {LLM_MODEL}")
    response = ollama.chat(model=LLM_MODEL, messages=messages, stream=False, 
                           options={"num_predict": 128, "num_ctx": 256, 
                                    "num_thread": 3})
    safe_print(response.message.content)
    playAudio(response.message.content)  


def playAudio(msg: str):
    subprocess.run(["termux-tts-speak", msg]) 


def main():

    # Audio file to save voice command
    audioCommandFile = "audioRecording.m4a"

    wakeUpWordDetected = threading.Event() # Alerts all worker threads if a wake up word is detected
    WorkerThreadLock = threading.Lock()  # Lock for synchronizing access to the audio message queue

    # Start the TCP server and network communication in a separate process
    process0 = subprocess.Popen([sys.executable, "sendit.py", str(json_file)])

    # Start Ollama server for LLM
    process1 = subprocess.Popen(["ollama", "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # Audio Streamer thread from STDIN
    global audioStreamerWorker
    audioStreamerWorker = streamAudioWorkerThread()

    # Wake up word detection worker threads
    global wakeUpWorkers
    wakeUpWorkers = [wakeUpWordDetectorThread(name=f"WakeUpWordDetectorThread-{i+1}", 
                                        audioName=f"wakeUpWord-{i+1}.m4a", 
                                        wakeUpWordDetectedSignal=wakeUpWordDetected,
                                        workerThreadSyncLock = WorkerThreadLock, # Lock for synchronizing access to the audio message queue)
                                        audioStreamer = audioStreamerWorker)  
                                        for i in range(NUM_WORKER_THREADS)] 
    # Release threads
    audioStreamerWorker.daemon = True 
    audioStreamerWorker.start()

    for worker in wakeUpWorkers:
        worker.daemon = True
        worker.start()

    while True:

        # Check if the process is running
        if process0.poll() is not None:
           safe_print("[Main]: sendit.py has stopped. Restarting...")
           process0 = subprocess.Popen([sys.executable, "sendit.py", str(json_file)])

        if process1.poll() is not None:
           safe_print("[Main]: Ollama LLM server has stopped. Restarting...")
           process1 = subprocess.Popen(["ollama", "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        # Wait until the wake-up word is detected
        wakeUpWordDetected.wait()  

        # Pause worker threads to keep them from consuming audio chunks
        for worker in wakeUpWorkers:
            worker.pause()

        # Delete the voice command audio file if it exists
        if os.path.exists(audioCommandFile):
            os.remove(audioCommandFile)
            safe_print(f"[Main]: Deleted existing {audioCommandFile} file.")
        
        # Say yes! to notify user that wake-up word was detected
        # subprocess.run(["termux-tts-speak", "Yes!"])   
        playAudio("Yes!")

        # Flush the message queue filled with the audio stream chunks
        audioStreamerWorker.flushStdinBuffer()
        audioStreamerWorker.flushAudioStreamQueue()

        # If wakeup word found, flush audio stream,
        # save a larger audio chuck and transcribe audio file
        recordingText = voiceCommand(audioStreamer=audioStreamerWorker)

        # If a valid recording was made and the file exists
        if recordingText != None:
            
            # Pause audioStreamer worker to prevent the queue from filling up while
            # the audio command is being processed
            audioStreamerWorker.pause()

            # Returns true if the voice command meets requirements to send instruction to 
            # a client via TCP
            validCommand = processRecordingText(recordingText)

            if validCommand == False:
                # Check if the LLM enable flag is set
                if not f_enableLLM == True:
                    # Send to LLM for processing if no valid command was found
                    safe_print("[Main]: Sending to LLM for processing...")
                    ExecOllama(recordingText)
                else:
                    safe_print("[Main]: Invalid voice command!")

            # Restart audio stream worker thread
            audioStreamerWorker.unpause()

        # Reset the event for the next detection
        wakeUpWordDetected.clear()  

        audioStreamerWorker.flushStdinBuffer()
        audioStreamerWorker.flushAudioStreamQueue()

        # Restart the worker threads
        for worker in wakeUpWorkers:
            worker.unpause()


# Initialize the parser
parser = argparse.ArgumentParser()

# Add arguments
parser.add_argument("Client_Json", type=str, help="Path to the JSON file containing client list and instructions")
parser.add_argument("--noLLM", action="store_true")

# Parse the arguments
args = parser.parse_args()

json_file = args.Client_Json
f_enableLLM = args.noLLM

# Open the JSON file and load the clients list
if os.path.exists(json_file):
    with open(json_file, 'r') as f:
        clientsJson = json.load(f)
        safe_print(f"Loaded clients from {json_file}: {clientsList}")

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
    safe_print(f"Added client: {client['clientName']} with IP: {client['clientIP']}")
    safe_print(f"Commands for {client['clientName']}: {commands}")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        shutDown()
        safe_print("\n🛑 Stopping!")
        os._exit(0)