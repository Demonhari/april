const assert = require("node:assert/strict");
const SpeechStream = require("../../apps/desktop/web/speech_stream.js");

const stream = new SpeechStream();
assert.deepEqual(stream.push("First sentence. Sec"), ["First sentence."]);
assert.deepEqual(stream.push("ond sentence! Third"), ["Second sentence!"]);
assert.deepEqual(stream.finish(), ["Third"]);

const lines = new SpeechStream();
assert.deepEqual(lines.push("One line\nTwo line\n"), ["One line", "Two line"]);
assert.deepEqual(lines.finish(), []);

const code = new SpeechStream();
assert.deepEqual(code.push("Before. ```swift\nsecret"), ["Before."]);
assert.deepEqual(code.push(" body ``` After."), ["I've put the code in chat."]);
assert.deepEqual(code.finish(), ["After."]);

const openCode = new SpeechStream();
assert.deepEqual(openCode.push("Plain text before fence\n```js\n"), ["Plain text before fence"]);
assert.deepEqual(openCode.push("private_code()"), []);
assert.deepEqual(openCode.push("```\nClosed."), ["I've put the code in chat."]);
assert.deepEqual(openCode.finish(), ["Closed."]);

const cap = new SpeechStream(40);
const capped = cap.push("A complete sentence. ")
  .concat(cap.push("Another complete sentence. "))
  .concat(cap.finish());
assert.ok(capped.includes("The rest is in chat."));
assert.ok(capped.filter(chunk => chunk !== "The rest is in chat.").join(" ").length <= 40);
assert.ok(capped.join(" ").length <= 40);

console.log("speech stream chunking: ok");
