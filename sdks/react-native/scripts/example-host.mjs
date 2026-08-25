#!/usr/bin/env node

/**
 * Generate the native host used by the React Native example.
 *
 * The repository deliberately does not commit a generated RN android/ios
 * project: those projects contain machine-specific Pods and Gradle state and
 * change shape between RN releases. This generator keeps the reproducible
 * wiring in source control and lets a clean clone create the host with the
 * same command on every maintainer machine.
 */

import { existsSync, lstatSync, mkdirSync, openSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { spawn, spawnSync } from "node:child_process";

const packageRoot = resolve(import.meta.dirname, "..");
const exampleRoot = join(packageRoot, "example");
const generatedRoot = join(exampleRoot, ".generated");
const hostName = "VeritasBridgeHost";
const hostRoot = join(generatedRoot, hostName);
const iosSdkRoot = resolve(packageRoot, "../ios/Sources/VeritasSDK");
const rnVersion = process.env.VERITAS_RN_VERSION || "0.76.9";
const cliVersion = process.env.VERITAS_RN_CLI_VERSION || "15.0.1";
const iosBackgroundTaskIdentifier = "com.veritas.sdk.offline-upload";

function hasStaticIosBackgroundTaskRegistration() {
  const source = join(iosSdkRoot, "OfflineUploadQueue.swift");
  if (!existsSync(source)) return false;
  const contents = readFileSync(source, "utf8");
  return contents.includes("@objc(registerBackgroundTask)")
    && /public static func registerBackgroundTask\(\)\s*->\s*Bool/.test(contents);
}

function fail(message) {
  console.error(`example host: ${message}`);
  process.exitCode = 1;
}

function replaceOnce(path, pattern, replacement, description) {
  const source = readFileSync(path, "utf8");
  if (source.includes(replacement)) return;
  const next = source.replace(pattern, replacement);
  if (next === source) throw new Error(`could not ${description} in ${path}`);
  writeFileSync(path, next);
}

function appendOnce(path, text) {
  const source = readFileSync(path, "utf8");
  if (!source.includes(text.trim())) writeFileSync(path, `${source.trimEnd()}\n${text}`);
}

function run(command, args, cwd, env = process.env) {
  const result = spawnSync(command, args, { cwd, env, stdio: "inherit" });
  if (result.error) throw result.error;
  if (result.status !== 0) throw new Error(`${command} ${args.join(" ")} exited ${result.status}`);
}

function runForOutput(command, args, cwd, env = process.env) {
  const result = spawnSync(command, args, { cwd, env, encoding: "utf8" });
  if (result.error) throw result.error;
  if (result.status !== 0) {
    process.stderr.write(result.stdout || "");
    process.stderr.write(result.stderr || "");
    throw new Error(`${command} ${args.join(" ")} exited ${result.status}`);
  }
  return result.stdout;
}

// Metro's PID lands here so rn-e2e.sh can kill it once the Maestro run (which
// happens after this process has already exited) is done. Started fully
// detached — not just backgrounded — because a child of this process tree
// does not reliably survive this script's own process exiting in a
// non-interactive shell (no terminal for RN CLI to open one itself).
const metroPidFile = join(hostRoot, ".metro.pid");

function startMetro(env) {
  const log = openSync(join(hostRoot, ".metro.log"), "a");
  const child = spawn("npx", ["react-native", "start", "--reset-cache"], {
    cwd: hostRoot,
    env,
    detached: true,
    stdio: ["ignore", log, log],
  });
  child.unref();
  writeFileSync(metroPidFile, String(child.pid));
  return child.pid;
}

async function waitForMetroHealthy(timeoutMs = 60_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const response = await fetch("http://localhost:8081/status");
      if (response.ok && (await response.text()).includes("packager-status:running")) return;
    } catch {
      // not up yet
    }
    await new Promise((r) => setTimeout(r, 1000));
  }
  throw new Error(`Metro did not report healthy on :8081 within ${timeoutMs}ms — see ${join(hostRoot, ".metro.log")}`);
}

function requireCommand(command, prerequisite) {
  const result = spawnSync(command, ["--version"], { stdio: "ignore" });
  if (result.error || result.status !== 0) {
    throw new Error(
      `${prerequisite} is required for the ${command} example; install it and ensure the '${command}' command is on PATH`,
    );
  }
}

function relativePath(from, to) {
  const path = relative(from, to).replaceAll("\\", "/");
  return path.startsWith(".") ? path : `./${path}`;
}

function patchAndroid() {
  const android = join(hostRoot, "android");
  const settings = join(android, "settings.gradle");
  const rootBuild = join(android, "build.gradle");
  const appBuild = join(android, "app/build.gradle");
  const manifest = join(android, "app/src/main/AndroidManifest.xml");
  if (![settings, rootBuild, appBuild, manifest].every(existsSync)) {
    throw new Error("the React Native CLI did not create the expected Android host files");
  }

  const hostToSdks = relativePath(android, resolve(packageRoot, ".."));
  appendOnce(settings, `
// Veritas local native SDK. The React Native bridge is discovered and linked
// by the standard React Native autolinking command from node_modules.
include ':veritas-sdk'
project(':veritas-sdk').projectDir = file('${hostToSdks}/android')
`);

  const rootSource = readFileSync(rootBuild, "utf8");
  const patchedRoot = rootSource.replace(
    /(ndkVersion\s*[=:]\s*["'])([^"']+)(["'])/,
    (_match, prefix, _version, suffix) => `${prefix}27.1.12297006${suffix}`,
  );
  if (patchedRoot !== rootSource) writeFileSync(rootBuild, patchedRoot);

  replaceOnce(
    appBuild,
    /dependencies\s*\{/,
    "dependencies {\n    // The autolinked bridge depends on this local native SDK project.\n    implementation project(':veritas-sdk')",
    "link the local Veritas SDK",
  );

  replaceOnce(
    manifest,
    /<manifest([^>]*)>/,
    '<manifest$1>\n    <uses-permission android:name="android.permission.CAMERA" />',
    "declare camera permission",
  );
}

function patchIos() {
  const ios = join(hostRoot, "ios");
  const podfile = join(ios, "Podfile");
  const info = join(ios, hostName, "Info.plist");
  const appDelegate = join(ios, hostName, "AppDelegate.mm");
  if (![podfile, info, appDelegate].every(existsSync)) {
    throw new Error("the React Native CLI did not create the expected iOS host files");
  }

  const hostToExample = relativePath(ios, exampleRoot);
  const pods = `
  # The repository-local wrapper exposes the SwiftPM target without copying
  # its source. Its Sources/VeritasSDK entries are symlinks into sdks/ios.
  pod 'VeritasSDK', :path => File.expand_path('${hostToExample}', __dir__)
`;
  const podSource = readFileSync(podfile, "utf8");
  if (!podSource.includes("pod 'VeritasSDK'")) {
    const next = podSource.replace(/(target\s+["'][^"']+["']\s+do\s*\n)/, `$1${pods}`);
    if (next === podSource) throw new Error("could not add Veritas pods to the generated Podfile");
    writeFileSync(podfile, next);
  }

  if (!readFileSync(podfile, "utf8").includes("fmt_apple_clang_compatible")) {
    const fmtWorkaround = `

    # React Native 0.76.9 vendors fmt 11.0.2, whose Apple Clang detection
    # enables a consteval path rejected by Apple Clang 21 (Xcode 26.4+).
    # Preserve fmt's existing behavior on older toolchains and disable that
    # path only for the incompatible compiler generation. Remove this after
    # the pinned React Native version carries fmt 11.1 or newer.
    fmt_base = installer.sandbox.root + 'fmt/include/fmt/base.h'
    if File.exist?(fmt_base)
      fmt_source = File.read(fmt_base)
      fmt_apple_clang_detection = '#elif defined(__apple_build_version__) && __apple_build_version__ < 14000029L'
      fmt_apple_clang_compatible = <<~'FMT'.strip
        #elif defined(__apple_build_version__) && \\
            (__apple_build_version__ < 14000029L || __apple_build_version__ >= 21000000L)
      FMT
      unless fmt_source.include?(fmt_apple_clang_compatible)
        fmt_patched = fmt_source.sub(fmt_apple_clang_detection, fmt_apple_clang_compatible)
        raise 'Unsupported fmt header: cannot apply the Apple Clang 21 compatibility fix' if fmt_patched == fmt_source
        File.write(fmt_base, fmt_patched)
      end
    end
`;
    const source = readFileSync(podfile, "utf8");
    const next = source.replace(/(\n {4}react_native_post_install\([\s\S]*?\n {4}\)\n)/, `$1${fmtWorkaround}`);
    if (next === source) throw new Error("could not add the fmt compatibility fix to the generated Podfile");
    writeFileSync(podfile, next);
  }

  let infoSource = readFileSync(info, "utf8");
  let infoEntries = "";
  if (!infoSource.includes("NSCameraUsageDescription")) {
    infoEntries += "\t<key>NSCameraUsageDescription</key>\n\t<string>Veritas uses the camera to capture identity evidence.</string>\n";
  }
  if (!infoSource.includes("BGTaskSchedulerPermittedIdentifiers")) {
    infoEntries += `\t<key>BGTaskSchedulerPermittedIdentifiers</key>\n\t<array>\n\t\t<string>${iosBackgroundTaskIdentifier}</string>\n\t</array>\n`;
  }
  if (infoEntries) {
    const next = infoSource.replace(/<\/dict>\s*<\/plist>\s*$/, `${infoEntries}</dict>\n</plist>\n`);
    if (next === infoSource) throw new Error(`could not add Veritas entries to ${info}`);
    infoSource = next;
  }
  if (!infoSource.includes("NSCameraUsageDescription")) {
    throw new Error(`could not declare camera usage in ${info}`);
  }
  if (!infoSource.includes(iosBackgroundTaskIdentifier)) {
    throw new Error(`could not permit the Veritas background task in ${info}`);
  }
  writeFileSync(info, infoSource);

  if (hasStaticIosBackgroundTaskRegistration()) {
    replaceOnce(
      appDelegate,
      "#import <React/RCTBundleURLProvider.h>",
      "#import <React/RCTBundleURLProvider.h>\n\n#import <VeritasSDK/VeritasOfflineUploadQueue.h>",
      "import VeritasSDK in the generated AppDelegate",
    );
    replaceOnce(
      appDelegate,
      /(didFinishLaunchingWithOptions:\(NSDictionary \*\)launchOptions\s*\n\{)/,
      "$1\n  VeritasRegisterOfflineUploadBackgroundTask();",
      "register the Veritas background task during app launch",
    );
  }
}

function writeHostConfig(tarballName) {
  const app = join(hostRoot, "App.tsx");
  const sourceApp = join(exampleRoot, "src/App.tsx");
  writeFileSync(app, readFileSync(sourceApp));
  writeFileSync(join(hostRoot, "index.js"), "import {AppRegistry} from 'react-native';\nimport App from './App';\nimport {name as appName} from './app.json';\nAppRegistry.registerComponent(appName, () => App);\n");
  writeFileSync(join(hostRoot, "app.json"), `${JSON.stringify({ name: hostName, displayName: "Veritas Bridge Host" }, null, 2)}\n`);
  writeFileSync(join(hostRoot, "babel.config.js"), `module.exports = {\n  presets: ['module:@react-native/babel-preset'],\n  plugins: [['transform-inline-environment-variables', { include: ['VERITAS_SESSION_TOKEN', 'VERITAS_BASE_URL'] }]],\n};\n`);

  const packagePath = join(hostRoot, "package.json");
  const manifest = JSON.parse(readFileSync(packagePath, "utf8"));
  manifest.name = "veritas-bridge-host";
  manifest.private = true;
  manifest.dependencies = {
    ...(manifest.dependencies || {}),
    "@veritas/react-native": `file:${relativePath(hostRoot, join(generatedRoot, tarballName))}`,
  };
  manifest.devDependencies = {
    ...(manifest.devDependencies || {}),
    "babel-plugin-transform-inline-environment-variables": "^0.4.0",
  };
  manifest.scripts = {
    ...(manifest.scripts || {}),
    // --no-packager: Metro is started explicitly by startMetro() below, detached
    // from this process tree, so it survives past this npm/node process exiting
    // and stays up for the Maestro run that follows in rn-e2e.sh. Without the
    // flag, react-native run-android/run-ios races its own packager start
    // against the app's first bundle fetch, and in a non-interactive shell
    // (no terminal for RN CLI to open) that packager doesn't reliably survive
    // past this command returning — the app then either hits a hard
    // "Unable to load script" or, if the timing is worse, boots against no
    // packager at all.
    "example:android": "react-native run-android --no-packager",
    "example:ios": "react-native run-ios --no-packager",
  };
  writeFileSync(packagePath, `${JSON.stringify(manifest, null, 2)}\n`);
}

function checkHost() {
  const required = [
    "App.tsx",
    "index.js",
    "app.json",
    "babel.config.js",
    "android/settings.gradle",
    "android/app/build.gradle",
    "ios/Podfile",
  ];
  const missing = required.filter((path) => !existsSync(join(hostRoot, path)));
  if (missing.length) throw new Error(`generated host is missing ${missing.join(", ")}`);
  const wiringMarkers = {
    "android/settings.gradle": "Veritas local native SDK",
    "android/app/build.gradle": "project(':veritas-sdk')",
    "ios/Podfile": "pod 'VeritasSDK'",
  };
  for (const path of [...Object.keys(wiringMarkers), "babel.config.js"]) {
    const source = readFileSync(join(hostRoot, path), "utf8");
    if (wiringMarkers[path] && !source.includes(wiringMarkers[path])) {
      throw new Error(`${path} does not contain Veritas host wiring`);
    }
  }
  if (!readFileSync(join(hostRoot, "ios/Podfile"), "utf8").includes("fmt_apple_clang_compatible")) {
    throw new Error("ios/Podfile does not contain the Apple Clang 21 fmt compatibility fix");
  }
  const infoSource = readFileSync(join(hostRoot, `ios/${hostName}/Info.plist`), "utf8");
  if (!infoSource.includes(iosBackgroundTaskIdentifier)) {
    throw new Error("ios/Info.plist does not permit the Veritas background task identifier");
  }
  if (hasStaticIosBackgroundTaskRegistration()) {
    const appDelegate = readFileSync(join(hostRoot, `ios/${hostName}/AppDelegate.mm`), "utf8");
    if (!appDelegate.includes("#import <VeritasSDK/VeritasOfflineUploadQueue.h>")
        || !appDelegate.includes("VeritasRegisterOfflineUploadBackgroundTask();")) {
      throw new Error("ios/AppDelegate.mm does not register the Veritas background task during app launch");
    }
  }
  const hostManifest = JSON.parse(readFileSync(join(hostRoot, "package.json"), "utf8"));
  const dependency = hostManifest.dependencies?.["@veritas/react-native"];
  if (!dependency?.startsWith("file:../") || !dependency.endsWith(".tgz")) {
    throw new Error(`generated host must install @veritas/react-native from an npm tarball (got ${dependency})`);
  }
  const installedPackage = join(hostRoot, "node_modules/@veritas/react-native");
  if (!existsSync(installedPackage) || lstatSync(installedPackage).isSymbolicLink()) {
    throw new Error("generated host did not install @veritas/react-native as a real package tree");
  }
  if (existsSync(join(installedPackage, "example"))) {
    throw new Error("the packed React Native bridge unexpectedly contains its repository example");
  }
  console.log(`example host: ${hostRoot} is configured; no token is stored on disk`);
}

function checkSource() {
  const required = [
    join(exampleRoot, "src/App.tsx"),
    join(exampleRoot, "VeritasSDK.podspec"),
    join(packageRoot, "VeritasReactNative.podspec"),
    join(packageRoot, "android/build.gradle"),
  ];
  const missing = required.filter((path) => !existsSync(path));
  if (missing.length) throw new Error(`generator source is missing ${missing.join(", ")}`);
  const swiftSources = [
    "CaptureQuality.swift",
    "DocumentCapture.swift",
    "EdgeGuideOverlay.swift",
    "FaceGuideOverlay.swift",
    "JourneyClient.swift",
    "LivenessCapture.swift",
    "VeritasSDK.swift",
  ];
  if (existsSync(join(iosSdkRoot, "UploadCompression.swift"))) swiftSources.push("UploadCompression.swift");
  if (hasStaticIosBackgroundTaskRegistration()) swiftSources.push("OfflineUploadQueue.swift");
  const missingLinks = swiftSources.filter((name) => {
    const path = join(exampleRoot, "Sources/VeritasSDK", name);
    return !existsSync(path) || !lstatSync(path).isSymbolicLink();
  });
  if (missingLinks.length) {
    throw new Error(`iOS wrapper symlinks are missing or materialized: ${missingLinks.join(", ")}`);
  }
  console.log(`example host: generator sources ready (${swiftSources.length} iOS wrapper symlinks)`);
}

function generate() {
  mkdirSync(generatedRoot, { recursive: true });
  if (existsSync(hostRoot)) rmSync(hostRoot, { recursive: true, force: true });
  const packOutput = runForOutput(
    "npm",
    ["pack", "--ignore-scripts", "--pack-destination", generatedRoot, "--json"],
    packageRoot,
  );
  const packResult = JSON.parse(packOutput);
  const tarballName = packResult[0]?.filename;
  if (!tarballName || !tarballName.endsWith(".tgz") || !existsSync(join(generatedRoot, tarballName))) {
    throw new Error("npm pack did not produce the React Native SDK tarball");
  }
  run("npx", [
    "--yes",
    `@react-native-community/cli@${cliVersion}`,
    "init",
    hostName,
    "--version",
    rnVersion,
    "--skip-install",
    "--skip-git-init",
  ], generatedRoot);
  writeHostConfig(tarballName);
  patchAndroid();
  patchIos();
  run("npm", ["install", "--no-audit", "--no-fund"], hostRoot);
  checkHost();
}

const command = process.argv[2] || "host";
if (command === "check") {
  try {
    checkSource();
    if (existsSync(hostRoot)) checkHost();
  } catch (error) { fail(error.message); }
} else if (!["host", "android", "ios"].includes(command)) {
  fail(`usage: npm run example:${command} is not a valid command (host, android, ios, check)`);
} else if (!process.env.VERITAS_SESSION_TOKEN?.trim()) {
  fail("set VERITAS_SESSION_TOKEN to a sandbox session token; no API key is accepted by the host");
} else {
  try {
    if (command === "ios") requireCommand("pod", "CocoaPods");
    run("npm", ["run", "build"], packageRoot);
    generate();
    if (command === "android") {
      const env = { ...process.env, VERITAS_BASE_URL: process.env.VERITAS_BASE_URL || "http://10.0.2.2:8000" };
      const metroPid = startMetro(env);
      console.log(`example host: Metro started detached (pid ${metroPid}, ${metroPidFile})`);
      await waitForMetroHealthy();
      console.log("example host: Metro healthy on :8081");
      run("npm", ["run", "example:android"], hostRoot, env);
    } else if (command === "ios") {
      run("pod", ["install"], join(hostRoot, "ios"));
      const env = { ...process.env, VERITAS_BASE_URL: process.env.VERITAS_BASE_URL || "http://127.0.0.1:8000" };
      const metroPid = startMetro(env);
      console.log(`example host: Metro started detached (pid ${metroPid}, ${metroPidFile})`);
      await waitForMetroHealthy();
      console.log("example host: Metro healthy on :8081");
      run("npm", ["run", "example:ios"], hostRoot, env);
    }
  } catch (error) {
    fail(error.message);
  }
}
