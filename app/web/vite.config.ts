import tailwindcss from "@tailwindcss/vite";
import { tanstackStart } from "@tanstack/react-start/plugin/vite";
import viteReact from "@vitejs/plugin-react";
import { nitro } from "nitro/vite";
import { defineConfig } from "vite";

export default defineConfig(({ command }) => {
  const defaultMockInDev =
    command === "serve" &&
    process.env["VITE_USE_MOCK_API"] === undefined &&
    !process.env["SWITCHBOARD_URL"];

  return {
    ...(defaultMockInDev
      ? {
          define: {
            "import.meta.env.VITE_USE_MOCK_API": JSON.stringify("true"),
          },
        }
      : {}),
    resolve: {
      tsconfigPaths: true,
    },
    plugins: [
      tanstackStart({
        server: { entry: "server" },
      }),
      nitro({
        preset: "cloudflare-module",
        cloudflare: {
          wrangler: {
            name: "clocktower",
            workers_dev: true,
            preview_urls: true,
            routes: [{ pattern: "clocktower.littlefuzzydinos.com", custom_domain: true }],
            vars: {
              SWITCHBOARD_URL: "https://switchboard-room-802867741875.us-east1.run.app",
            },
          },
        },
      }),
      viteReact(),
      tailwindcss(),
    ],
  };
});
