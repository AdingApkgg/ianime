import { expect, test, spyOn } from "bun:test";
import { nextLine, recordLine, switchOnError } from "../app/lib/line-health";
import type { Line } from "../app/lib/library";

function line(host: string, id: number): Line {
  return {id, name: host, quality: "HLS", manifest: `https://${host}/${id}.m3u8?token=private`};
}

test("清单失败立即换线，播放中的普通分片错误交给 HLS 恢复", () => {
  for (const detail of ["manifestLoadError", "manifestLoadTimeOut", "manifestParsingError", "levelLoadError"]) {
    expect(switchOnError(false, detail, false)).toBeTrue();
  }
  expect(switchOnError(false, "fragLoadError", false)).toBeFalse();
  expect(switchOnError(false, "levelLoadError", true)).toBeFalse();
  expect(switchOnError(true, "fragLoadError", true)).toBeTrue();
});

test("同会话不同集避开失败主机，手选恢复或过期后恢复原优先级", () => {
  const time = spyOn(Date, "now").mockReturnValue(1000);
  const a = line("first.invalid", 1);
  const next = [line("first.invalid", 2), line("backup.invalid", 3)];
  try {
    recordLine(a, true);
    expect(nextLine(next)).toBe(1);
    recordLine(next[0], false);
    expect(nextLine(next)).toBe(0);
    recordLine(a, true);
    time.mockReturnValue(301001);
    expect(nextLine(next)).toBe(0);
  } finally {
    recordLine(a, false);
    time.mockRestore();
  }
});

test("所有线路降权仍有兜底，每轮尝试有上限，字节镜像独立处理", () => {
  const lines = [line("primary.invalid", 1), line("secondary.invalid", 2)];
  try {
    recordLine(lines[0], true);
    expect(nextLine([lines[0]])).toBe(0);
    expect(nextLine([{...lines[0], asset_key:"file"}, lines[1]])).toBe(0);
    expect(nextLine(lines, new Set([1]))).toBe(0);
    recordLine(lines[1], true);
    expect(nextLine(lines)).toBe(0);
    expect(nextLine(lines, new Set([0]))).toBe(1);
    expect(nextLine(lines, new Set([0,1]))).toBe(-1);
  } finally {
    lines.forEach(item => recordLine(item, false));
  }
});
