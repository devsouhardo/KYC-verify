import { test } from "node:test";
import assert from "node:assert/strict";
import {
  setNativeModuleForTesting,
  start,
  Veritas,
  VeritasSDK,
  type NativeStartOptions,
  type NativeVeritasModule,
} from "./index";

type NativeListener = (event: unknown) => void;

function fakeNative(): NativeVeritasModule & {
  emit(type: string, payload: Record<string, string>): void;
  options?: NativeStartOptions;
  stopped: number;
} {
  let listener: NativeListener | undefined;
  const module: NativeVeritasModule & {
    emit(type: string, payload: Record<string, string>): void;
    options?: NativeStartOptions;
    stopped: number;
  } = {
    start(options) {
      module.options = options;
    },
    stop() {
      module.stopped += 1;
    },
    addListener(_eventName, nextListener) {
      listener = nextListener;
      return { remove: () => { listener = undefined; } };
    },
    emit(type, payload) {
      listener?.({ type, ...payload });
    },
    stopped: 0,
  };
  return module;
}

test("init holds token", () => {
  const sdk = new VeritasSDK("tok_test");
  assert.equal(sdk.token, "tok_test");
});

test("mount forwards Web SDK event names and exact payload keys", async () => {
  const native = fakeNative();
  const log: Array<[string, Record<string, string>]> = [];
  const completed: Record<string, string>[] = [];
  const errors: Record<string, string>[] = [];
  const handle = Veritas.mount({
    token: "tok_test",
    baseURL: "https://verify.example",
    nativeModule: native,
    onEvent: (type, payload) => log.push([type, payload]),
    onComplete: (payload) => completed.push(payload),
    onError: (payload) => errors.push(payload),
  });

  await handle.started;
  assert.deepEqual(native.options, { token: "tok_test", baseURL: "https://verify.example" });
  native.emit("ready", { status: "pending" });
  native.emit("step", { name: "capture", ignored: "not-contract" });
  native.emit("completed", { status: "approved" });
  native.emit("error", { code: "unavailable" });

  assert.deepEqual(log, [
    ["ready", { status: "pending" }],
    ["step", { name: "capture" }],
    ["completed", { status: "approved" }],
    ["error", { code: "unavailable" }],
  ]);
  assert.deepEqual(completed, [{ status: "approved" }]);
  assert.deepEqual(errors, [{ code: "unavailable" }]);

  handle.unmount();
  handle.stop();
  assert.equal(native.stopped, 1);
  native.emit("step", { name: "result" });
  assert.equal(log.length, 4);
});

test("mount derives token and origin from the Web SDK session URL", async () => {
  const native = fakeNative();
  const handle = start({
    url: "https://verify.example/s/sess_123",
    nativeModule: native,
  });
  await handle.started;
  assert.deepEqual(native.options, { token: "sess_123", baseURL: "https://verify.example" });
  handle.unmount();
  setNativeModuleForTesting(undefined);
});

test("start failure becomes the Web SDK unavailable event", async () => {
  let listener: NativeListener | undefined;
  const codes: string[] = [];
  const native: NativeVeritasModule = {
    start: async () => { throw new Error("native unavailable"); },
    addListener(_name, nextListener) {
      listener = nextListener;
      return { remove: () => undefined };
    },
  };
  const handle = new VeritasSDK("tok_test", "https://verify.example").start({
    nativeModule: native,
    onError: (payload) => codes.push(payload.code),
  });
  await assert.doesNotReject(handle.started);
  listener?.({ type: "error", code: "unavailable" });
  assert.deepEqual(codes, ["unavailable", "unavailable"]);
  handle.unmount();
});

test("missing credentials emit unavailable without calling native", async () => {
  let starts = 0;
  const native = fakeNative();
  native.start = () => { starts += 1; };
  const codes: string[] = [];
  const handle = mountMissing(native, (payload) => codes.push(payload.code));
  await Promise.resolve();
  assert.equal(starts, 0);
  assert.deepEqual(codes, ["unavailable"]);
  handle.unmount();
});

function mountMissing(native: NativeVeritasModule, onError: (payload: { code: string }) => void) {
  return Veritas.mount({ nativeModule: native, onError });
}

test("autoCapture reaches the native module only when the host opts in", async () => {
  const off = fakeNative();
  const plain = Veritas.mount({
    token: "tok_test",
    baseURL: "https://verify.example",
    nativeModule: off,
  });
  await plain.started;
  assert.equal("autoCapture" in (off.options ?? {}), false);
  plain.unmount();

  const on = fakeNative();
  const coordinated = start({
    url: "https://verify.example/s/sess_123",
    autoCapture: true,
    nativeModule: on,
  });
  await coordinated.started;
  assert.deepEqual(on.options, {
    token: "sess_123",
    baseURL: "https://verify.example",
    autoCapture: true,
  });
  coordinated.unmount();
  setNativeModuleForTesting(undefined);
});
