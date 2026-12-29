"use strict";
/** Whether a clip that failed may be tried again. One that ran into the time limit may once more, no more often.
 *  `slow`: how often each clip did, kept by the caller. */
function mayRetryClip(slow, filePath, error) {
  if (!error || (error.code !== "ETIMEDOUT" && !error.signal)) return true;
  slow.set(filePath, (slow.get(filePath) || 0) + 1);
  return slow.get(filePath) < 2;
}

module.exports = { mayRetryClip };
