# homely.py
# Smart home assistant designed to be run on an old android phone via termux

import argparse
import os
import asyncio
import json
import socket
from dataclasses import dataclass

clientsList = []  # List to hold all possible clients information
activeClients = []  # List to hold active client connections
server = None  # Global variable to hold the server instance

@dataclass
class Client:
    ip: str
    name: str

# Arguments
# 1. Local IP address (Will attempt to get automatically)
# 2. Port (Have a default value)
# 3. json file with client list and instructions

def getLocalIp():
    # Get the local IP address of the machine
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # Does not actually establish a connection; works offline
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        print(f"Local IP address determined: {ip}")
    except Exception:
        print("Could not determine local IP address. Defaulting to 0.0.0.0")
        ip = "0.0.0.0"
    finally:
        s.close()
    return ip

async def clientHandler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
     # Extract IP and Port from the connected socket
    ip, port = writer.get_extra_info('peername')
    client_id = f"{ip}:{port}"
    print(f"📡 Connection established with {client_id}")
   
   # Check if the client is part of the list of valid clients
    clientRecognized = False
    for client in clientsList:
        if client.ip == ip:
            print(f"✅ Recognized client: {client.name} ({client.ip})")
            activeClients.append(writer)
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
        print(f"Loaded clients from {json_file}: {clientsList}")

# Fill the clients list with Client objects
for client in clientsJson:
    clientsList.append(Client(
        ip=client["clientIP"],
        name=client["clientName"],
    ))
    print(f"Added client: {client['clientName']} with IP: {client['clientIP']}")


# Shutdown the server
async def shutServer():
    global server
    if server is not None:
        server.close()
        await server.wait_closed()

# Setup TCP server
async def main():
    server = await asyncio.start_server(clientHandler, ip_address, port)
    print(f"🚀 TCP Network Router listening on {ip_address}:{port}")
    async with server:
        await server.serve_forever()
        
if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        asyncio.run(shutServer())
        print("\n🛑 Server shut down.")


