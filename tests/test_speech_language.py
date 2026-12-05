"""Native voice selection and streaming prose without Apple hardware."""
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from native_duplex import DuplexAudio
from speech import Speaker, SpeechChunks
from speech_language import detect_reply_language, select_installed_voice

VOICES=[{"id":"english","name":"English voice","locale":"en_US","default":True},
        {"id":"malayalam","name":"Malayalam voice","locale":"ml-IN"},
        {"id":"tamil","name":"Tamil voice","locale":"ta-IN"},
        {"id":"hindi","name":"Hindi voice","locale":"hi-IN"}]


class SpeechLanguageTests(unittest.TestCase):
    def test_script_selection_and_ambiguous_fallback_are_explicit(self):
        with patch("speech_language.sys.platform","linux"):
            self.assertEqual(detect_reply_language("മലയാളത്തിൽ വിശദീകരിക്കാം.")[0],"ml")
            self.assertEqual(detect_reply_language("தமிழில் விரிவாக பேசலாம்.")[0],"ta")
            self.assertEqual(detect_reply_language("यह एक विस्तृत जवाब है।"),("hi","Devanagari script fallback"))
            self.assertEqual(detect_reply_language("Here is the explanation."),("en","Latin script fallback"))
            self.assertEqual(detect_reply_language("OK.")[0],"")

    def test_auto_matches_installed_locale_and_explicit_owner_voice_wins(self):
        self.assertEqual(select_installed_voice(VOICES,"ml")["voice"],"malayalam")
        self.assertEqual(select_installed_voice(VOICES,"en")["voice"],"english")
        selected=select_installed_voice(VOICES,"ml",explicit="english")
        self.assertEqual(selected["mode"],"explicit")
        self.assertEqual(selected["voice"],"english")

    def test_unavailable_language_does_not_claim_a_matching_voice_or_download(self):
        value=select_installed_voice(VOICES[:1],"ml")
        self.assertEqual(value["voice"],"")
        self.assertTrue(value["fallback"])
        self.assertIn("No installed Malayalam voice",value["notice"])
        self.assertIn("macOS default voice",value["notice"])

    def test_on_device_recognition_can_disambiguate_non_english_latin_text(self):
        recognizer=SimpleNamespace(dominantLanguageForString_=Mock(return_value="fr"))
        with patch("speech_language.sys.platform","darwin"),patch.dict("sys.modules",{"NaturalLanguage":SimpleNamespace(NLLanguageRecognizer=recognizer)}):
            self.assertEqual(detect_reply_language("Voici une explication complète."),("fr","on-device language recognition"))
            self.assertEqual(detect_reply_language("OK.")[0],"")
        recognizer.dominantLanguageForString_.assert_called_once()

    def test_code_links_and_split_citations_never_become_spoken_metadata(self):
        chunks=SpeechChunks()
        first=chunks.feed('A sourced answer. [1](<https://example.com> "Source 1: Title.')
        second=chunks.feed('") Another sentence.\n~~~python\nprint("DO NOT SPEAK")\n~~')
        last=chunks.feed('~\nUse `private_call()` carefully. [2]\n',final=True)
        spoken=" ".join(first+second+last)
        self.assertIn("A sourced answer.",spoken)
        self.assertIn("Another sentence.",spoken)
        self.assertIn("Use carefully.",spoken)
        for excluded in ("example.com","Source 1","Title","DO NOT SPEAK","private_call","[2]"):
            self.assertNotIn(excluded,spoken)


class NativeSelectionTests(unittest.TestCase):
    def setUp(self):
        self.voices=[];self.spoken=[]
        owner=self
        class Synth:
            @classmethod
            def alloc(cls):return cls()
            def init(self):return self
            def stopSpeaking(self):pass
            def setVoice_(self,value):owner.voices.append(value);return True
            def setRate_(self,value):pass
            def setVolume_(self,value):pass
            def startSpeakingString_(self,text):owner.spoken.append(text);return True
        mocked=patch.dict("sys.modules",{"AppKit":SimpleNamespace(NSSpeechSynthesizer=Synth)})
        mocked.start();self.addCleanup(mocked.stop)
        platform=patch("speech_language.sys.platform","linux")
        platform.start();self.addCleanup(platform.stop)
        self.speaker=Speaker();self.speaker._run=lambda fn:fn();self.speaker.voices=lambda:list(VOICES)

    def test_one_reply_keeps_voice_stable_and_next_explicit_read_reselects(self):
        self.assertTrue(self.speaker._say("This reply starts in English."))
        self.assertTrue(self.speaker._say("മലയാളത്തിൽ ഒരു ചെറിയ ഉദ്ധരണി."))
        self.assertEqual(self.voices,["english","english"])
        self.assertTrue(self.speaker.speak("മലയാളത്തിൽ പുതിയ മറുപടി തുടങ്ങാം."))
        self.assertEqual(self.voices[-1],"malayalam")
        self.assertEqual(self.speaker.voice_status()["language"],"ml")

    def test_brief_acknowledgement_does_not_lock_the_language(self):
        self.speaker._say("OK.")
        self.speaker._say("മലയാളത്തിൽ വിശദമായി പറയാം.")
        self.assertEqual(self.voices,[None,"malayalam"])

    def test_explicit_voice_is_preserved_and_reset_removes_account_preference(self):
        self.speaker.configure("english",175,1)
        self.speaker.speak("മലയാളത്തിൽ പുതിയ മറുപടി.")
        self.assertEqual(self.voices[-1],"english")
        self.assertEqual(self.speaker.voice_status()["mode"],"explicit")
        self.speaker.reset_preferences()
        self.speaker.speak("മലയാളത്തിൽ പുതിയ മറുപടി.")
        self.assertEqual(self.voices[-1],"malayalam")

    def test_missing_language_resets_previous_voice_and_is_visible(self):
        self.speaker.speak("മലയാളത്തിൽ മറുപടി പറയാം.")
        self.speaker.voices=lambda:VOICES[:1]
        self.speaker.speak("മലയാളത്തിൽ മറ്റൊരു മറുപടി.")
        self.assertIsNone(self.voices[-1])
        self.assertTrue(self.speaker.voice_status()["fallback"])
        self.assertIn("No installed Malayalam",self.speaker.voice_status()["notice"])

    def test_explicit_read_aloud_uses_prose_filter_too(self):
        self.speaker.speak('Explanation.\n```python\nsecret_code()\n```\nMore prose. [1](<https://example.com> "Source 1: Title")')
        self.assertIn("More prose.",self.spoken[-1])
        self.assertNotIn("secret_code",self.spoken[-1])
        self.assertNotIn("example.com",self.spoken[-1])

    def test_shared_audio_graph_chooses_its_own_installed_voice_inventory(self):
        graph=DuplexAudio.__new__(DuplexAudio)
        graph.lock=threading.RLock();graph._closed=False;graph.engine=object();graph._play_generation=0;graph._voice_selection={}
        graph.player=SimpleNamespace(stop=Mock())
        graph.synth=SimpleNamespace(stopSpeakingAtBoundary_=Mock(),writeUtterance_toBufferCallback_=Mock())
        graph.echo=SimpleNamespace(spoken=Mock());graph._call=lambda fn:fn()
        class Voice:
            def __init__(self,row):self.row=row
            def identifier(self):return self.row["id"]
            def name(self):return self.row["name"]
            def language(self):return self.row["locale"]
            def quality(self):return 1
        utterance=SimpleNamespace(setVoice_=Mock(),setRate_=Mock(),setVolume_=Mock())
        installed={row["id"]:Voice(row) for row in VOICES}
        graph.audio=SimpleNamespace(AVSpeechBoundaryImmediate=0,
            AVSpeechUtterance=SimpleNamespace(speechUtteranceWithString_=lambda text:utterance),
            AVSpeechSynthesisVoice=SimpleNamespace(speechVoices=lambda:list(installed.values()),voiceWithIdentifier_=lambda ident:installed.get(ident)))
        self.assertTrue(graph.speak("മലയാളത്തിൽ മറുപടി.",{"automatic_language":"ml","language_method":"script matching"}))
        utterance.setVoice_.assert_called_with(installed["malayalam"])
        self.assertEqual(graph.voice_status()["voice"],"malayalam")
        self.assertTrue(graph.speak("മലയാളത്തിൽ മറുപടി.",{"voice":"english","automatic_language":"ml"}))
        utterance.setVoice_.assert_called_with(installed["english"])


if __name__=="__main__":unittest.main()
