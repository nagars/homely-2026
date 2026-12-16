# homely.py
# Smart home assistant designed to be run on an old android phone via termux

import argparse
from csv import writer
import os
import asyncio
import json
import struct
import socket
import fcntl

from dataclasses import dataclass

clientsList = []  # List to hold all possible clients information
activeClients = {}  # Map of IP -> active client writer
tcpServer = None  # Global variable to hold the server instance
ipcServer = None  # Global variable to hold the IPC server instance

IPC_PATH = '/data/data/com.termux/files/home/homely-2026/homely/homelyIpc.sock'  # Path for the IPC socket

@dataclass
class Client:
    ip: str
    name: str

# Arguments
# 1. Local IP address (Will attempt to get automatically)
# 2. Port (Have a default value)
# 3. json file with client list and instructions

def getLocalIp(interface: str = "wlan0") -> str | None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        ifreq = struct.pack("256s", interface[:15].encode("utf-8"))
        res = fcntl.ioctl(sock.fileno(), 0x8915, ifreq)  # SIOCGIFADDR
        ip = socket.inet_ntoa(res[20:24])
        print(f"Local IP address determined: {ip}")
    except OSError:
        print("Could not determine local IP address. Defaulting to 0.0.0.0")
        ip = "0.0.0.0"
    finally:
        sock.close()
    return ip
    
async def clientHandler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    
    # Extract IP and Port from the connected socket
    ip, port = writer.get_extra_info('peername')
    client_id = f"{ip}:{port}"
    print(f"📡 Connection established with {client_id}")
   
    # Check if the client is part of the list of valid clients
    # If yes, add writer instance with client ip to aciveClients dictionary
    clientRecognized = False
    for client in clientsList:
        if client.ip == ip:
            print(f"✅ Recognized client: {client.name} ({client.ip})")
            activeClients[ip] = writer
            clientRecognized = True
            break
    
    # If not, close the connection
    if clientRecognized == False:
        print(f"❌ Unrecognized client attempted to connect: {client_id}")
        writer.write(b"Unrecognized client. Connection will be closed.\n")
        await writer.drain()
        writer.close()
        await writer.wait_closed()
        return
    
    # Assume client is valid
    try:
        while True:
            # Code pauses here and waits indefinitely for data from IPC handler
            cmd = await reader.readline()

            if not cmd:
                print("Client process disconnected cleanly.")
                break  # Only exits loop if client device closes the connection

            # Send cmd to client
            writer.write(cmd)
            await writer.drain()

    except asyncio.IncompleteReadError:
        print(f"Client {client_id} disconnected unexpectedly.")
    except Exception as e:
        print(f"Error handling client {client_id}: {e}")
    finally:
        if activeClients.get(ip) is writer:
            activeClients.pop(ip, None)      
        writer.close()
        await writer.wait_closed()
        print(f"Connection with {client_id} closed and cleaned up.")

async def funnelDataToClient(data):

    message = data.decode().strip()
    print(f"Received IPC message: {message}")
    
    # Decode message as "IP:command"
    try:
        ip, command = message.split(":", 1)
    except ValueError:
        print(f"[!] Error: Invalid message format received: {message}")
        return

    # Send the command to the appropriate client handler
    targetWriter = activeClients.get(ip)
    if targetWriter is None:
        print(f"[!] No active client connection found for IP {ip}")
        return

    # Forward the command to the client
    try:
        targetWriter.write(f"{command}\n".encode("utf-8"))
        await targetWriter.drain()
        print(f"➡️ Forwarded IPC command to {ip}: {command}")
    except ConnectionResetError:
        print(f"[!] Client {ip} disconnected while receiving command.")
        if activeClients.get(ip) is targetWriter:
            activeClients.pop(ip, None)      
    except Exception as e:
        print(f"[!] Failed to forward to {ip}: {e}")
        if activeClients.get(ip) is targetWriter:
            activeClients.pop(ip, None)      

async def ipcHandler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    # Handle IPC connections
    print("IPC connection established.")
    
    try:
        while True:
            # Code pauses here and waits indefinitely for data
            data = await reader.readline() 
            
            if not data:
                print("Producer process disconnected cleanly.")
                break  # Only exits loop if process closes the connection
            
            await funnelDataToClient(data)
            
    except asyncio.IncompleteReadError:
        print("Producer process disconnected unexpectedly.")
    except Exception as e:
        print(f"Error handling IPC: {e}")
    finally:
        writer.close()
        await writer.wait_closed()
        print("IPC connection closed and cleaned up.")


# 1. Initialize the parser
parser = argparse.ArgumentParser()

# 2. Add arguments
parser.add_argument("-i", "-I", "--IP_Address", type=str, help="The IP address of your machine")
parser.add_argument("-p", "-P", "--port", type=int, help="Port number for the TCP server", default=8080)
parser.add_argument("Client_Json", type=str, help="Path to the JSON file containing client list and instructions")

# 3. Parse the arguments
args = parser.parse_args()

ip_address = args.IP_Address
port = args.port
json_file = args.Client_Json

# Check args
if ip_address is None:
    ip_address = getLocalIp()

# Open the JSON file and load the clients list
if os.path.exists(json_file):
    with open(json_file, 'r') as f:
        clientsJson = json.load(f)
        print(f"Loaded clients from {json_file}")

# Fill the clients list with Client objects
for client in clientsJson:
    clientsList.append(Client(
        ip=client["clientIP"],
        name=client["clientName"],
    ))
    print(f"Added client: {client['clientName']} with IP: {client['clientIP']}")

# Shutdown the server
async def shutServer():
    global tcpServer, ipcServer
    if tcpServer is not None:
        tcpServer.close()
        await tcpServer.wait_closed()
    if ipcServer is not None:
        ipcServer.close()
        await ipcServer.wait_closed()

# Setup TCP server
async def main():
    global tcpServer, ipcServer
    tcpServer = await asyncio.start_server(clientHandler, ip_address, port)
    ipcServer = await asyncio.start_unix_server(ipcHandler, IPC_PATH, cleanup_socket=True)

    print(f"🚀 TCP Network Router listening on {ip_address}:{port}")
    print(f"🚀 IPC Server listening on {IPC_PATH}")
    async with tcpServer, ipcServer:
        await asyncio.gather(
            tcpServer.serve_forever(),
            ipcServer.serve_forever(),
        )
    
if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        asyncio.run(shutServer())
        print("\n🛑 Server shut down.")


