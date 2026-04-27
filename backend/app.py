from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from web3 import Web3
from dotenv import load_dotenv
import os
import json
import time
from pathlib import Path
from typing import Optional

# ── Load environment ──────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).parent
load_dotenv(BASE_DIR / ".env")

app = FastAPI(
    title="Blockchain Toll Payment API",
    description="FASTag-like toll payment using Ethereum smart contracts and GPS",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Web3 Connection ───────────────────────────────────────────────────────────
RPC_URL = os.getenv("RPC_URL", "http://127.0.0.1:8545")
w3 = Web3(Web3.HTTPProvider(RPC_URL))

# Traveller account (pays tolls)
TRAVELLER_PK      = os.getenv("TRAVELLER_PRIVATE_KEY")
traveller_account = w3.eth.account.from_key(TRAVELLER_PK) if TRAVELLER_PK else None

# Contract addresses
TOLL_TOKEN_ADDRESS = os.getenv("TOLL_TOKEN_ADDRESS")
TOLL_PAY_ADDRESS   = os.getenv("TOLL_PAY_ADDRESS")


def load_abi(name: str) -> list:
    """Load contract ABI from local JSON artifact."""
    artifact_path = BASE_DIR / "contracts" / f"{name}.json"
    if not artifact_path.exists():
        raise RuntimeError(
            f"ABI file not found: {artifact_path}\n"
            "Run: cd hardhat && pnpm hardhat compile && pnpm hardhat run scripts/deploy.js"
        )
    with open(artifact_path) as f:
        return json.load(f)["abi"]


def get_contracts():
    """Load contract instances (lazy, so startup doesn't fail before deployment)."""
    if not TOLL_TOKEN_ADDRESS or not TOLL_PAY_ADDRESS:
        raise HTTPException(
            status_code=503,
            detail="Contracts not deployed yet. Run deploy.js first and check backend/.env"
        )
    try:
        token_abi   = load_abi("TollToken")
        tollpay_abi = load_abi("TollPay")
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))

    token   = w3.eth.contract(address=Web3.to_checksum_address(TOLL_TOKEN_ADDRESS), abi=token_abi)
    tollpay = w3.eth.contract(address=Web3.to_checksum_address(TOLL_PAY_ADDRESS),   abi=tollpay_abi)
    return token, tollpay


def send_tx(tx, private_key: str, label: str = "transaction") -> str:
    """Sign, send, and wait for a transaction. Returns tx hash."""
    signed  = w3.eth.account.sign_transaction(tx, private_key)
    tx_hash = w3.eth.send_raw_transaction(signed.rawTransaction)
    receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=60)

    if receipt.status != 1:
        raise HTTPException(status_code=500, detail=f"{label} reverted on-chain")

    return tx_hash.hex()


# ── Routes ────────────────────────────────────────────────────────────────────

# @app.get("/", tags=["Status"])
# async def root():
#     """Health check - confirms blockchain connection."""
#     connected = w3.is_connected()
#     return {
#         "status"       : "Toll API Live" if connected else "Blockchain Disconnected",
#         "blockchain"   : "Connected" if connected else "ERROR - is Hardhat node running?",
#         "block_number" : w3.eth.block_number if connected else None,
#         "rpc_url"      : RPC_URL,
#         "contracts"    : {
#             "toll_token": TOLL_TOKEN_ADDRESS or "NOT DEPLOYED",
#             "toll_pay"  : TOLL_PAY_ADDRESS   or "NOT DEPLOYED",
#         },
#         "traveller"    : traveller_account.address if traveller_account else "NOT SET",
#     }


# @app.get("/booth/check", tags=["Toll Booths"])
# async def check_booth_at_location(
#     lat: float = Query(..., description="GPS Latitude  (e.g. 28.5)"),
#     lon: float = Query(..., description="GPS Longitude (e.g. 77.2)"),
# ):
#     """
#     Check if there is a toll booth at the given GPS coordinates.
#     Use this before paying to preview the toll fee.
#     """
#     _, tollpay = get_contracts()
#     lat_int = int(lat * 1_000_000)
#     lon_int = int(lon * 1_000_000)

#     try:
#         booth_id, fee, name, found = tollpay.functions.getFeeAtLocation(lat_int, lon_int).call()
#     except Exception as e:
#         raise HTTPException(status_code=400, detail=str(e))

#     if not found:
#         return {"found": False, "message": "No active toll booth at this location"}

#     return {
#         "found"    : True,
#         "booth_id" : booth_id,
#         "name"     : name,
#         "fee_toll" : float(w3.from_wei(fee, "ether")),
#         "fee_wei"  : str(fee),
#         "gps"      : {"lat": lat, "lon": lon},
#     }


@app.get("/booths", tags=["Toll Booths"])
async def list_booths():
    """List all registered toll booths on the blockchain."""
    _, tollpay = get_contracts()

    try:
        count = tollpay.functions.boothCount().call()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    booths = []
    for i in range(count):
        b = tollpay.functions.booths(i).call()
        # b = (lat, lon, fee, name, active)
        booths.append({
            "booth_id"  : i,
            "name"      : b[3],
            "lat"       : b[0] / 1_000_000,
            "lon"       : b[1] / 1_000_000,
            "fee_toll"  : float(w3.from_wei(b[2], "ether")),
            "active"    : b[4],
        })

    return {"booth_count": count, "booths": booths}


@app.post("/pay-toll", tags=["Toll Payment"])
async def pay_toll(
    lat: float = Query(..., description="GPS Latitude"),
    lon: float = Query(..., description="GPS Longitude"),
):
    if not w3.is_connected():
        raise HTTPException(status_code=503, detail="Cannot connect to blockchain node")

    if not traveller_account:
        raise HTTPException(status_code=503, detail="TRAVELLER_PRIVATE_KEY not set in .env")

    token, tollpay = get_contracts()

    lat_int = int(lat * 1_000_000)
    lon_int = int(lon * 1_000_000)

    # ── Step 1: Check booth exists at location ────────────────────────────
    try:
        booth_id, fee, booth_name, found = tollpay.functions.getFeeAtLocation(lat_int, lon_int).call()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Contract call failed: {e}")

    if not found:
        raise HTTPException(
            status_code=400,
            detail=f"No toll booth at GPS ({lat}, {lon}). "
                   f"Try lat=28.5, lon=77.2 for NH-48 Delhi-Gurugram."
        )

    # ── Step 2: Check traveller balance ──────────────────────────────────
    balance = token.functions.balanceOf(traveller_account.address).call()
    if balance < fee:
        raise HTTPException(
            status_code=400,
            detail=f"Insufficient TOLL balance. "
                   f"Have: {w3.from_wei(balance, 'ether')} TOLL, "
                   f"Need: {w3.from_wei(fee, 'ether')} TOLL"
        )

    # ── Step 3: Approve TollPay to spend tokens ───────────────────────────
    nonce = w3.eth.get_transaction_count(traveller_account.address)

    approve_tx = token.functions.approve(
        Web3.to_checksum_address(TOLL_PAY_ADDRESS), fee
    ).build_transaction({
        "from"    : traveller_account.address,
        "nonce"   : nonce,
        "gas"     : 100_000,
        "gasPrice": w3.to_wei("20", "gwei"),
    })

    approve_hash = send_tx(approve_tx, TRAVELLER_PK, "Approval")

    # ── Step 4: Execute toll payment on smart contract ───────────────────
    nonce = w3.eth.get_transaction_count(traveller_account.address)

    pay_tx = tollpay.functions.payToll(lat_int, lon_int).build_transaction({
        "from"    : traveller_account.address,
        "nonce"   : nonce,
        "gas"     : 300_000,
        "gasPrice": w3.to_wei("20", "gwei"),
    })

    pay_hash = send_tx(pay_tx, TRAVELLER_PK, "TollPayment")

    # ── Step 5: Get updated stats ─────────────────────────────────────────
    total_paid, trip_count = tollpay.functions.getTravellerStats(traveller_account.address).call()
    new_balance = token.functions.balanceOf(traveller_account.address).call()

    return {
        "success"       : True,
        "message"       : f"Toll paid at {booth_name}",
        "booth"         : {
            "id"  : booth_id,
            "name": booth_name,
        },
        # "payment"       : {
        #     "amount_toll"   : float(w3.from_wei(fee, "ether")),
        #     "amount_wei"    : str(fee),
        # },
        "gps"           : {"lat": lat, "lon": lon},
        "transactions"  : {
            "approve_tx": f"0x{approve_hash}" if not approve_hash.startswith("0x") else approve_hash,
            "payment_tx": f"0x{pay_hash}"     if not pay_hash.startswith("0x")     else pay_hash,
        },
        # "traveller"     : {
        #     "address"        : traveller_account.address,
        #     "balance_toll"   : float(w3.from_wei(new_balance, "ether")),
        #     "total_paid_toll": float(w3.from_wei(total_paid, "ether")),
        #     "total_trips"    : trip_count,
        # },
        "blockchain"    : {
            "network"        : "Hardhat Local",
            "chain_id"       : w3.eth.chain_id,
            "block_number"   : w3.eth.block_number,
            "timestamp"      : int(time.time()),
        },
    }


# @app.get("/traveller/stats", tags=["Traveller"])
# async def traveller_stats(
#     address: Optional[str] = Query(None, description="Wallet address (default: traveller from .env)")
# ):
#     """Get payment history and stats for a traveller wallet."""
#     token, tollpay = get_contracts()

#     addr = address or (traveller_account.address if traveller_account else None)
#     if not addr:
#         raise HTTPException(status_code=400, detail="Provide an address")

#     addr = Web3.to_checksum_address(addr)

#     balance              = token.functions.balanceOf(addr).call()
#     total_paid, trips    = tollpay.functions.getTravellerStats(addr).call()

#     return {
#         "address"       : addr,
#         "balance_toll"  : float(w3.from_wei(balance, "ether")),
#         "total_paid_toll": float(w3.from_wei(total_paid, "ether")),
#         "total_trips"   : trips,
#     }


# @app.post("/booth/register", tags=["Admin"])
# async def register_booth(
#     lat    : float = Query(..., description="Latitude  (e.g. 19.076)"),
#     lon    : float = Query(..., description="Longitude (e.g. 72.877)"),
#     fee    : float = Query(..., description="Fee in TOLL tokens (e.g. 5.0)"),
#     name   : str   = Query(..., description="Booth name (e.g. 'Mumbai-Pune Toll Plaza')"),
# ):
#     """
#     Register a new toll booth (requires authority private key in .env).
#     Only the authority account can register booths.
#     """
#     auth_pk = os.getenv("AUTHORITY_PRIVATE_KEY")
#     if not auth_pk:
#         raise HTTPException(status_code=503, detail="AUTHORITY_PRIVATE_KEY not set")

#     auth_account = w3.eth.account.from_key(auth_pk)
#     _, tollpay = get_contracts()

#     lat_int = int(lat * 1_000_000)
#     lon_int = int(lon * 1_000_000)
#     fee_wei = w3.to_wei(fee, "ether")

#     nonce = w3.eth.get_transaction_count(auth_account.address)
#     tx = tollpay.functions.registerBooth(lat_int, lon_int, fee_wei, name).build_transaction({
#         "from"    : auth_account.address,
#         "nonce"   : nonce,
#         "gas"     : 300_000,
#         "gasPrice": w3.to_wei("20", "gwei"),
#     })

#     tx_hash = send_tx(tx, auth_pk, "RegisterBooth")
#     new_count = tollpay.functions.boothCount().call()

#     return {
#         "success" : True,
#         "booth_id": new_count - 1,
#         "name"    : name,
#         "lat"     : lat,
#         "lon"     : lon,
#         "fee_toll": fee,
#         "tx_hash" : tx_hash,
#     }
