// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "@openzeppelin/contracts/token/ERC20/IERC20.sol";

/**
 * @title TollPay
 * @dev Smart contract implementing blockchain-based toll payment (like India's FASTag).
 *
 * SMART CONTRACT LIFECYCLE:
 * 1. Identify Agreement  : Traveller & Toll Authority agree to use blockchain toll system
 * 2. Set Conditions      : GPS coordinates define each toll booth location
 * 3. Code Business Logic : payToll() executes automatically when GPS matches booth location
 * 4. Encryption/Auth     : Ethereum private keys authenticate traveller & authority identities
 * 5. Execution           : Token transfer occurs atomically - no intermediary needed
 * 6. Network Update      : All nodes record the transaction; immutable append-only ledger
 *
 * PARTIES:
 * - Traveller (msg.sender): Vehicle owner with TOLL token balance (like FASTag wallet)
 * - Authority (authority):  Toll booth operator who receives payment
 */
contract TollPay {
    IERC20 public tollToken;
    address public authority;

    // GPS tolerance in micro-degrees (±500m approx)
    uint256 public constant GPS_TOLERANCE = 5000;

    struct TollBooth {
        uint256 lat;       // Latitude * 1e6 (e.g., 28.5 → 28500000)
        uint256 lon;       // Longitude * 1e6 (e.g., 77.2 → 77200000)
        uint256 fee;       // Fee in wei (TOLL tokens)
        string  name;      // Human-readable booth name
        bool    active;    // Whether booth is accepting payments
    }

    // Mapping: boothId => TollBooth
    mapping(uint256 => TollBooth) public booths;
    uint256 public boothCount;

    // Payment history per traveller
    mapping(address => uint256) public totalPaid;
    mapping(address => uint256) public tripCount;

    // Events (immutable blockchain records)
    event TollPaid(
        address indexed traveller,
        address indexed authority,
        uint256 indexed boothId,
        uint256 amount,
        uint256 lat,
        uint256 lon,
        uint256 timestamp,
        string  boothName
    );

    event BoothRegistered(uint256 boothId, string name, uint256 lat, uint256 lon, uint256 fee);
    event BoothStatusChanged(uint256 boothId, bool active);

    modifier onlyAuthority() {
        require(msg.sender == authority, "Only toll authority");
        _;
    }

    constructor(address _token, address _authority) {
        tollToken = IERC20(_token);
        authority = _authority;

        // Pre-register default India NH-48 toll booth (Delhi-Gurugram)
        _registerBooth(28500000, 77200000, 10 * 10**18, "NH-48 Delhi-Gurugram Toll Plaza");
        _registerBooth(13330200, 77101400, 8 * 10**18,  "NH-275 Toll Plaza - Bengaluru-Mysore"); // Booth #1
        _registerBooth(13434200, 77069800, 7 * 10**18,  "NH-4 Toll Plaza - Bengaluru-Tumkur");// Booth #2  
        _registerBooth(13330200, 77101400, 12 * 10**18, "NH-48 Toll Plaza - Bengaluru-Chennai");    // Booth #3
        _registerBooth(13330201,77101401, 6 * 10**18 , "NH-48 Toll Plaza - Bengaluru-Pune");
          }

    /**
     * @dev Register a new toll booth (only authority)
     * @param lat Latitude * 1e6
     * @param lon Longitude * 1e6
     * @param fee Fee in TOLL token wei
     * @param name Human-readable booth name
     */
    function registerBooth(
        uint256 lat,
        uint256 lon,
        uint256 fee,
        string calldata name
    ) external onlyAuthority returns (uint256) {
        return _registerBooth(lat, lon, fee, name);
    }

    function _registerBooth(
        uint256 lat,
        uint256 lon,
        uint256 fee,
        string memory name
    ) internal returns (uint256) {
        uint256 id = boothCount++;
        booths[id] = TollBooth(lat, lon, fee, name, true);
        emit BoothRegistered(id, name, lat, lon, fee);
        return id;
    }

    /**
     * @dev Set booth active/inactive
     */
    function setBoothStatus(uint256 boothId, bool active) external onlyAuthority {
        booths[boothId].active = active;
        emit BoothStatusChanged(boothId, active);
    }

    /**
     * @dev Core toll payment function - executes when GPS matches a booth location.
     *
     * CONDITIONS (Smart Contract Logic):
     * - Traveller's GPS must be within GPS_TOLERANCE of a registered toll booth
     * - Traveller must have approved sufficient TOLL token balance
     * - Booth must be active
     *
     * EXECUTION:
     * - Transfers fee from traveller wallet → authority wallet atomically
     * - Emits TollPaid event (permanent, immutable record on blockchain)
     *
     * @param lat Current GPS latitude * 1e6
     * @param lon Current GPS longitude * 1e6
     */
    function payToll(uint256 lat, uint256 lon) external returns (uint256 boothId) {
        boothId = _findNearestBooth(lat, lon);
        TollBooth storage booth = booths[boothId];

        require(booth.active, "Toll booth inactive");

        // Transfer TOLL tokens: Traveller → Authority
        require(
            tollToken.transferFrom(msg.sender, authority, booth.fee),
            "Token transfer failed - check approval"
        );

        // Update traveller stats
        totalPaid[msg.sender] += booth.fee;
        tripCount[msg.sender]++;

        // Emit immutable blockchain record
        emit TollPaid(
            msg.sender,
            authority,
            boothId,
            booth.fee,
            lat,
            lon,
            block.timestamp,
            booth.name
        );

        return boothId;
    }

    /**
     * @dev Find nearest active booth within GPS_TOLERANCE
     */
    function _findNearestBooth(uint256 lat, uint256 lon) internal view returns (uint256) {
        for (uint256 i = 0; i < boothCount; i++) {
            TollBooth storage b = booths[i];
            if (!b.active) continue;

            uint256 dLat = lat > b.lat ? lat - b.lat : b.lat - lat;
            uint256 dLon = lon > b.lon ? lon - b.lon : b.lon - lon;

            if (dLat <= GPS_TOLERANCE && dLon <= GPS_TOLERANCE) {
                return i;
            }
        }
        revert("No toll booth at your GPS location");
    }

    /**
     * @dev Query toll fee at a GPS location (for UI preview)
     */
    function getFeeAtLocation(uint256 lat, uint256 lon) external view returns (
        uint256 boothId,
        uint256 fee,
        string memory name,
        bool found
    ) {
        for (uint256 i = 0; i < boothCount; i++) {
            TollBooth storage b = booths[i];
            if (!b.active) continue;
            uint256 dLat = lat > b.lat ? lat - b.lat : b.lat - lat;
            uint256 dLon = lon > b.lon ? lon - b.lon : b.lon - lon;
            if (dLat <= GPS_TOLERANCE && dLon <= GPS_TOLERANCE) {
                return (i, b.fee, b.name, true);
            }
        }
        return (0, 0, "", false);
    }

    /**
     * @dev Get traveller payment stats
     */
    function getTravellerStats(address traveller) external view returns (
        uint256 total,
        uint256 trips
    ) {
        return (totalPaid[traveller], tripCount[traveller]);
    }
}
