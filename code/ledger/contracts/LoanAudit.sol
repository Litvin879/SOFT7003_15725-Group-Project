// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;

contract LoanAudit {
    address public immutable issuer = msg.sender;
    mapping(string => bytes32) public auditHashes;

    event AuditRecorded(
        string applicationRef,
        bytes32 indexed auditHash,
        address indexed recordedBy
    );

    function recordAudit(string calldata applicationRef, bytes32 auditHash) external {
        require(msg.sender == issuer, "Only the issuer can record audits");
        require(bytes(applicationRef).length > 0, "Application reference required");
        require(auditHash != bytes32(0), "Audit hash is required");
        require(auditHashes[applicationRef] == bytes32(0), "Audit already recorded");

        auditHashes[applicationRef] = auditHash;
        emit AuditRecorded(applicationRef, auditHash, msg.sender);
    }
}
