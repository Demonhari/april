const assert = require("node:assert/strict");
const { matchVoiceCommand } = require("../../apps/desktop/web/voice_commands.js");

assert.equal(matchVoiceCommand("Hey April, bring up chat section please."), "show_chat");
assert.equal(matchVoiceCommand("April: hide the chat."), "hide_chat");
assert.equal(matchVoiceCommand("stop talking, please"), "stop_speaking");
assert.equal(matchVoiceCommand("goodbye April"), "end_conversation");
assert.equal(matchVoiceCommand("how do I show chat history in react"), null);
assert.equal(matchVoiceCommand("please bring up chat"), null);
assert.equal(matchVoiceCommand("we should stop talking about the chat"), null);
console.log("voice commands: ok");
