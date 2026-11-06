"use strict";
(function (root) {
  const COMMANDS = {
    show_chat: ["bring up chat", "bring up the chat", "bring up chat section", "show chat", "show me the chat", "open chat", "open the chat section"],
    hide_chat: ["hide chat", "hide the chat", "close chat", "close the chat section"],
    stop_speaking: ["stop", "stop talking", "be quiet", "quiet"],
    end_conversation: ["goodbye", "goodbye april", "bye april", "that's all", "that is all", "that's all for now", "stop listening", "go to sleep"],
  };
  function normalize(transcript) {
    let text = String(transcript || "").toLowerCase().replace(/[’]/g, "'")
      .replace(/[^a-z0-9'\s]/g, " ").replace(/\s+/g, " ").trim();
    text = text.replace(/^(?:hey april|ok april|april)\b\s*/, "");
    text = text.replace(/\s+please$/, "").trim();
    return text;
  }
  function matchVoiceCommand(transcript) {
    const text = normalize(transcript);
    for (const [command, phrases] of Object.entries(COMMANDS)) {
      if (phrases.includes(text)) return command;
    }
    return null;
  }
  root.AprilVoiceCommands = { matchVoiceCommand: matchVoiceCommand, normalize: normalize };
  if (typeof module !== "undefined" && module.exports) module.exports = root.AprilVoiceCommands;
})(typeof window !== "undefined" ? window : globalThis);
