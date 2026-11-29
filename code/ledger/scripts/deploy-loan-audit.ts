import { network } from "hardhat";

const { viem } = await network.create();
const client = await viem.getPublicClient();
if (await client.getChainId() !== 31337) {
  throw new Error("Deploy this demo only on the local Hardhat chain (31337).");
}
const audit = await viem.deployContract("LoanAudit");
console.log("LoanAudit deployed:", audit.address);
console.log("Authorised issuer:", await audit.read.issuer());
console.log("Use this address as AL_LOAN_AUDIT_ADDRESS in the listener terminal.");
