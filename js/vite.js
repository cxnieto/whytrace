import { transformAsync } from "@babel/core";
import jsx from "@babel/plugin-syntax-jsx";
import typescript from "@babel/preset-typescript";
import { relative } from "node:path";
import plugin from "./plugin.js";

/** Vite plugin. Put it before @vitejs/plugin-react. It does nothing in production builds. */
export default function whytrace({ include = /\/src\/.*\.[jt]sx?$/ } = {}) {
  let root = process.cwd();
  return {
    name: "whytrace",
    enforce: "pre",
    apply: "serve",
    configResolved: (config) => void (root = config.root),
    config: () => ({ optimizeDeps: { exclude: ["whytrace"] } }),
    async transform(code, id) {
      const file = id.split("?")[0];
      if (!include.test(file) || file.includes("/node_modules/")) return null;
      const out = await transformAsync(code, {
        filename: file,
        babelrc: false,
        configFile: false,
        sourceMaps: true,
        presets: /\.tsx?$/.test(file) ? [[typescript, { ignoreExtensions: true, allExtensions: true, isTSX: file.endsWith("x") }]] : [],
        plugins: [jsx, [plugin, { file: relative(root, file) }]],
      });
      return { code: out.code, map: out.map };
    },
  };
}
