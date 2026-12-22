import { definePlugin, runWorker } from "@paperclipai/plugin-sdk";
import { call, tools } from "./connector.js";

const plugin = definePlugin({
  async setup(ctx) {
    for (const { name } of tools) {
      ctx.connectors.register("acquisition", name, (args, { connection }) =>
        call(name, args, connection));
    }
  }
});
export default plugin;
runWorker(plugin, import.meta.url);
