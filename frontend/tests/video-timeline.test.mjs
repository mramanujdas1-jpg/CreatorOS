import test from "node:test";
import assert from "node:assert/strict";
import { cloneTimelineClip, reorderMainClips, splitTimelineClip } from "../js/video-timeline.mjs";

test("main video clips reorder by drop position and reflow without changing source trims", () => {
  const clips = [
    { id: "a", start_sec: 0, end_sec: 4, speed: 1, timeline_start: 0 },
    { id: "b", start_sec: 1, end_sec: 5, speed: 2, timeline_start: 4 },
    { id: "c", start_sec: 0, end_sec: 3, speed: 1, timeline_start: 6 },
  ];
  const reordered = reorderMainClips(clips, "c", 0);
  assert.deepEqual(reordered.map((clip) => clip.id), ["c", "a", "b"]);
  assert.deepEqual(reordered.map((clip) => clip.timeline_start), [0, 3, 7]);
  assert.deepEqual(clips.map((clip) => clip.timeline_start), [0, 4, 6]);
});

test("duplicate offsets keep each track clip's duration and do not mutate source", () => {
  const audio = { id: "a", timeline_start: 2, duration_sec: 7, volume: 0.4 };
  assert.deepEqual(cloneTimelineClip("audio", audio, "b"), {
    ...audio, id: "b", timeline_start: 9.1,
  });

  const title = { id: "t", start_sec: 3, end_sec: 6, text: "Title" };
  assert.deepEqual(cloneTimelineClip("text", title, "t2"), {
    ...title, id: "t2", start_sec: 6.1, end_sec: 9.1,
  });
  assert.equal(title.start_sec, 3);
});

test("split preserves source offsets on main and overlay clips", () => {
  const main = splitTimelineClip("main_video", {
    id: "m", start_sec: 2, end_sec: 10, speed: 2, timeline_start: 0,
  }, 1, "m2");
  assert.equal(main.left.end_sec, 4);
  assert.equal(main.right.start_sec, 4);

  const overlay = splitTimelineClip("overlay", {
    id: "o", start_sec: 3, duration_sec: 8, timeline_start: 2,
  }, 5, "o2");
  assert.equal(overlay.left.duration_sec, 3);
  assert.equal(overlay.right.timeline_start, 5);
  assert.equal(overlay.right.start_sec, 6);
  assert.equal(overlay.right.duration_sec, 5);
});

test("clips cannot be split too close to an edge", () => {
  assert.equal(splitTimelineClip("audio", { id: "a", duration_sec: 4, timeline_start: 2 }, 2.3, "a2"), null);
});
