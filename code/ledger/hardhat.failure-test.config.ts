import { defineConfig } from "hardhat/config";
import base from "./hardhat.config.ts";

//  This deliberately points at an unused local port instead of stopping the working node on port 8545.
export default defineConfig({
  ...base,
  networks: {
    ...base.networks,
    coreUnavailable: {
      type: "http",
      chainType: "l1",
      url: "http://127.0.0.1:18545",
      timeout: 5000,
    },
  },
});