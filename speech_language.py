"""Local reply-language selection from the available native voice inventory.

Apple voice APIs list voices available on the device. This module never asks
for a voice download or a remote detector. Script fallback is explicitly
labeled; Devanagari and Latin text do not uniquely identify a language.

https://developer.apple.com/documentation/avfaudio/avspeechsynthesisvoice/speechvoices()
https://developer.apple.com/documentation/appkit/nsspeechsynthesizer/availablevoices
"""
import re
import sys
import unicodedata

LANGUAGES={"en":"English","ml":"Malayalam","ta":"Tamil","hi":"Hindi"}


def detect_reply_language(text):
    if not isinstance(text,str):
        return "", "unavailable"
    text=text[:4000]
    letters=[char for char in text if unicodedata.category(char).startswith("L")]
    # A brief English acknowledgement should not freeze an entire Malayalam
    # reply to English before its substantive first sentence arrives.
    if sys.platform=="darwin" and len(letters)>=12:
        try:
            from NaturalLanguage import NLLanguageRecognizer
            value=NLLanguageRecognizer.dominantLanguageForString_(text)
            if isinstance(value,str) and re.fullmatch(r"[a-z]{2,3}(?:-[A-Za-z]{2,8})?",value):
                return value.split("-")[0], "on-device language recognition"
        except Exception:
            pass
    scripts={"ml":sum("\u0d00"<=char<="\u0d7f" for char in letters),
             "ta":sum("\u0b80"<=char<="\u0bff" for char in letters),
             "hi":sum("\u0900"<=char<="\u097f" for char in letters)}
    language,count=max(scripts.items(),key=lambda item:item[1])
    if count>=3 and count>=len(letters)*.3:
        return language, "Devanagari script fallback" if language=="hi" else "script matching"
    latin=sum(char.isascii() and char.isalpha() for char in letters)
    if latin>=12 and latin>=len(letters)*.85:
        return "en", "Latin script fallback"
    return "", "insufficient language evidence"


def select_installed_voice(voices,language,explicit="",previous="",method=""):
    inventory=[]
    for row in list(voices)[:250]:
        if (not isinstance(row,dict) or not isinstance(row.get("id"),str) or not row["id"] or len(row["id"])>250
                or not isinstance(row.get("locale",""),str)):
            continue
        inventory.append(row)
    if explicit:
        chosen=next((row for row in inventory if row["id"]==explicit),None)
        return {"mode":"explicit","voice":explicit,"locale":chosen.get("locale","") if chosen else "",
                "language":language,"method":"owner selection","fallback":False,
                "notice":"Using your selected installed voice." if chosen else "The selected voice is unavailable for this playback mode."}
    matching=[row for row in inventory if row.get("locale","").replace("_","-").split("-")[0].lower()==language and language]
    matching.sort(key=lambda row:(row["id"]!=previous, not row.get("female", False),
                                  -row.get("quality",0) if type(row.get("quality")) in (int,float) else 0,
                                  not row.get("default",False), row["id"]))
    if matching:
        row=matching[0]
        label=LANGUAGES.get(language,language)
        notice="Automatic voice: "+row.get("name",row["id"])+" · "+row.get("locale",language)+"."
        if "fallback" in method:
            notice+=" Language selected by "+method+"; choose a voice explicitly if needed."
        return {"mode":"auto","voice":row["id"],"locale":row.get("locale",language),"language":language,
                "method":method,"fallback":False,"notice":notice}
    notice=("No installed "+LANGUAGES.get(language,language)+" voice is available. Using the macOS default voice; install or select a matching voice in macOS settings."
            if language else "Reply language could not be identified yet. Using the macOS default voice.")
    return {"mode":"auto","voice":"","locale":"","language":language,"method":method,
            "fallback":True,"notice":notice}
