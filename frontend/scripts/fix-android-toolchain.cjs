// RN 0.83.10 pins Foojay 0.5, which references IBM_SEMERU removed in Gradle 9.
// https://github.com/reactwg/react-native-releases/issues/1349
const fs = require('node:fs');
const path = require('node:path');

const settings = path.join(__dirname, '../node_modules/@react-native/gradle-plugin/settings.gradle.kts');
const source = fs.readFileSync(settings, 'utf8');
const patched = source.replace(/(id\("org\.gradle\.toolchains\.foojay-resolver-convention"\)\.version\()"0\.5\.0"/,
  '$1"1.0.0"');
if (source !== patched) fs.writeFileSync(settings, patched);
