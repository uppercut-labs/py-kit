const { join } = require("node:path");
const fs = require("node:fs");
const version = require("./package.json").version;
const file = join("a", "b"); // expect: JS003

module.exports = { file, fs, version };
