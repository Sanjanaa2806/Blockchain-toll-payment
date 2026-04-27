// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "@openzeppelin/contracts/token/ERC20/ERC20.sol";

/**
 * @title TollToken
 * @dev ERC20 token used as currency for toll payments on the blockchain network.
 *      Represents the digital equivalent of India's FASTag balance.
 *      1 TOLL token = 1 toll unit (configurable per booth)
 */
contract TollToken is ERC20 {
    address public owner;

    constructor() ERC20("TollToken", "TOLL") {
        owner = msg.sender;
        // Mint 1,000,000 TOLL tokens to deployer (acts as central reserve)
        _mint(msg.sender, 1000000 * 10 ** decimals());
    }

    /**
     * @dev Mint additional tokens (only owner/authority can do this)
     */
    function mint(address to, uint256 amount) external {
        require(msg.sender == owner, "Not owner");
        _mint(to, amount);
    }
}
