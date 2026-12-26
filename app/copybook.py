"""Reviewed text only. Interpolate dates, localized slots and masked references."""

import re
import unicodedata

LANGS = ("en", "hinglish", "hi", "ta")
COPY = {
    "intro": (
        "Hi, I’m Tara, Dellivery’s automated delivery assistant. You can change the language above.",
        "Namaste, main Tara hoon, Dellivery ki automated delivery assistant. Aap upar language badal sakte hain.",
        "नमस्ते, मैं तारा हूँ, Dellivery की स्वचालित डिलीवरी सहायक। आप ऊपर भाषा बदल सकते हैं।",
        "வணக்கம், நான் தாரா, Dellivery-யின் தானியங்கி விநியோக உதவியாளர். மேலே மொழியை மாற்றலாம்.",
    ),
    "handoff": (
        "I’ve asked our support team to join this chat. You can leave a message while you wait.",
        "Support team ko bula liya hai. Koi jald hi yahan aapse baat karega. Tab tak aap message bhej sakte hain.",
        "सहायता टीम को बता दिया है। कोई सदस्य जल्द ही यहाँ आपसे जुड़ेगा। तब तक आप संदेश भेज सकते हैं।",
        "உதவிக் குழுவிடம் தெரிவித்துள்ளேன். ஒருவர் விரைவில் இந்த உரையாடலில் இணைவார். அதுவரை செய்தி அனுப்பலாம்.",
    ),
    "joined": (
        "Hello, I’m {alias} from Dellivery support. How can I help you?",
        "Namaste, main {alias} hoon, Dellivery support se. Kaise madad karoon?",
        "नमस्ते, मैं Dellivery सहायता टीम से {alias} हूँ। कैसे मदद करूँ?",
        "வணக்கம், நான் Dellivery உதவிக் குழுவின் {alias}. உங்களுக்கு எப்படி உதவலாம்?",
    ),
    "more": (
        "Can I help with anything else?",
        "Aur koi madad chahiye?",
        "क्या किसी और चीज़ में मदद चाहिए?",
        "வேறு உதவி வேண்டுமா?",
    ),
    "describe_issue": (
        "What else can I help with? You can also ask for an operator.",
        "Aur kis cheez mein madad chahiye? Aap operator ko bhi bula sakte hain.",
        "और किस चीज़ में मदद चाहिए? आप ऑपरेटर को भी बुला सकते हैं।",
        "வேறு என்ன உதவி வேண்டும்? உதவிக் குழுவையும் அழைக்கலாம்.",
    ),
    "thanks": (
        "Thanks for chatting with us. You can rate your experience below.",
        "Shukriya! Neeche apna feedback de sakte hain.",
        "धन्यवाद। आप नीचे अपना अनुभव बता सकते हैं।",
        "நன்றி. உங்கள் கருத்தைக் கீழே பகிரலாம்.",
    ),
    "status_ndr": (
        "The delivery attempt was unsuccessful.",
        "Delivery nahi ho paayi.",
        "डिलीवरी नहीं हो पाई।",
        "விநியோகம் நடைபெறவில்லை.",
    ),
    "status_delivered": (
        "The courier reports this parcel delivered.",
        "Courier ne parcel delivered mark kiya hai.",
        "कूरियर के अनुसार डिलीवरी हो गई है।",
        "பார்சல் வழங்கப்பட்டதாகக் கூரியர் தெரிவித்துள்ளது.",
    ),
    "status_unknown": (
        "I couldn’t verify the courier status. Please try again or ask for support.",
        "Courier status verify nahi hua. Phir se try karein ya madad maangein.",
        "स्थिति की पुष्टि नहीं हुई। फिर प्रयास करें या सहायता माँगें।",
        "நிலையை உறுதிப்படுத்த முடியவில்லை. மீண்டும் முயலவும் அல்லது உதவி கேட்கவும்.",
    ),
    "CUSTOMER_NOT_REACHABLE": (
        "We missed you. Which day and slot should we try again?",
        "Aapse contact nahi hua. Kis din aur kis slot mein delivery karein?",
        "आपसे संपर्क नहीं हो पाया। किस दिन और किस समय दोबारा आएँ?",
        "உங்களைத் தொடர்புகொள்ள முடியவில்லை. எந்த நாள், எந்த நேரத்தில் மீண்டும் வரலாம்?",
    ),
    "FUTURE_DELIVERY_REQUESTED": (
        "Which new delivery date and slot work for you?",
        "Nayi delivery kis din aur kis slot mein chahiye?",
        "नई डिलीवरी के लिए दिन और समय बताइए।",
        "புதிய விநியோக நாள் மற்றும் நேரத்தைச் சொல்லுங்கள்.",
    ),
    "ADDRESS_ISSUE": (
        "Please send the house number and street, a landmark and PIN.",
        "House number, gali, paas ka landmark aur PIN bhejiye.",
        "मकान नंबर, गली, पास की पहचान और पिनकोड भेजें।",
        "வீட்டு எண், தெரு, அருகிலுள்ள அடையாளம் மற்றும் அஞ்சல் குறியீட்டை அனுப்புங்கள்.",
    ),
    "COD_NOT_READY": (
        "Cash unavailable? Reply prepaid to request a payment link or choose a new slot.",
        "Cash nahi hai? Prepaid link ke liye prepaid likhein ya naya slot batayein.",
        "नकद नहीं है? भुगतान लिंक के लिए ऑनलाइन लिखें या नया समय बताएँ।",
        "பணம் இல்லையா? கட்டண இணைப்புக்கு ஆன்லைன் என எழுதுங்கள் அல்லது வேறு நேரம் சொல்லுங்கள்.",
    ),
    "CUSTOMER_REFUSED": (
        "Do you still want this parcel or should we return it?",
        "Parcel abhi bhi chahiye ya wapas bhejein?",
        "पार्सल अभी भी चाहिए या वापस भेजें?",
        "இந்தப் பார்சல் வேண்டுமா அல்லது திருப்பி அனுப்பவா?",
    ),
    "menu": (
        "1 New slot · 2 Address · 3 Prepaid · 4 Return · 5 Human help",
        "1 Naya slot · 2 Pata · 3 Prepaid · 4 Wapas · 5 Madad",
        "1 नया समय · 2 पता · 3 ऑनलाइन · 4 वापसी · 5 सहायता",
        "1 புதிய நேரம் · 2 முகவரி · 3 ஆன்லைன் · 4 திருப்பி அனுப்பு · 5 உதவி",
    ),
    "morning": ("morning", "subah", "सुबह", "காலை"),
    "afternoon": ("afternoon", "dopahar", "दोपहर", "மதியம்"),
    "evening": ("evening", "shaam", "शाम", "மாலை"),
    "reattempt": (
        "Confirm {date}, {slot}? Reply yes or send a correction.",
        "{date}, {slot} confirm karein? Haan ya badlaav bhejiye.",
        "{date}, {slot} की डिलीवरी तय करें? हाँ लिखें या बदलाव बताएँ।",
        "{date}, {slot} வரலாமா? ஆம் என எழுதுங்கள் அல்லது மாற்றம் சொல்லுங்கள்.",
    ),
    "payment-mode": (
        "Switch to prepaid and request a payment link? Reply yes.",
        "Prepaid karke payment link mangayein? Haan likhein.",
        "ऑनलाइन भुगतान का लिंक मँगाएँ? हाँ लिखें।",
        "ஆன்லைன் கட்டண இணைப்பைக் கோரலாமா? ஆம் என எழுதுங்கள்.",
    ),
    "address": (
        "Use your corrected address, house {house}, landmark supplied, PIN ending {pin}? Reply yes.",
        "Naya pata, ghar {house}, landmark aur PIN ke aakhri ank {pin} sahi hain? Haan likhein.",
        "नया पता, मकान {house}, दी गई पहचान और पिन के अंतिम अंक {pin} सही हैं? हाँ लिखें।",
        "புதிய முகவரி, வீடு {house}, அடையாளம், அஞ்சல் குறியீட்டின் கடைசி எண்கள் {pin} சரியா? ஆம் என எழுதுங்கள்.",
    ),
    "rto": (
        "Return this parcel to the sender? Reply yes to confirm.",
        "Parcel wapas bhejein? Haan likhkar confirm karein.",
        "पार्सल वापस भेजें? पुष्टि के लिए हाँ लिखें।",
        "பார்சலைத் திருப்பி அனுப்பவா? ஆம் என உறுதிப்படுத்துங்கள்.",
    ),
    "ok_reattempt": (
        "Delivery scheduled for {date}, {slot}.",
        "Delivery {date}, {slot} ke liye book ho gayi.",
        "डिलीवरी {date}, {slot} के लिए तय हो गई है।",
        "{date}, {slot} விநியோகம் பதிவு செய்யப்பட்டது.",
    ),
    "ok_address": (
        "Your address has been updated.",
        "Pata update ho gaya.",
        "पता बदल दिया गया है।",
        "முகவரி புதுப்பிக்கப்பட்டது.",
    ),
    "ok_payment-mode": (
        "Prepaid request accepted. The payment link comes from the delivery system.",
        "Prepaid request accept ho gayi. Link delivery system se aayega.",
        "ऑनलाइन भुगतान का अनुरोध स्वीकार हुआ। लिंक डिलीवरी सिस्टम से आएगा।",
        "ஆன்லைன் கட்டணக் கோரிக்கை ஏற்கப்பட்டது. இணைப்பு விநியோக அமைப்பிலிருந்து வரும்.",
    ),
    "ok_rto": (
        "Return confirmed. Thank you.",
        "Wapasi confirm ho gayi. Dhanyavaad.",
        "वापसी की पुष्टि हो गई है। धन्यवाद।",
        "திருப்பி அனுப்புவது உறுதியானது. நன்றி.",
    ),
    "pin": (
        "Please check the PIN and send six valid digits.",
        "PIN check karke 6 digits bhejiye.",
        "पिनकोड जाँचकर छह सही अंक भेजें।",
        "அஞ்சல் குறியீட்டைச் சரிபார்த்து ஆறு இலக்கங்களை அனுப்புங்கள்.",
    ),
    "city": (
        "Which city? Reply City followed by its name.",
        "Kaunsa shehar? City likhkar naam bhejein.",
        "कौन सा शहर? City लिखकर नाम भेजें।",
        "எந்த நகரம்? City என்று எழுதி பெயரை அனுப்புங்கள்.",
    ),
    "landmark": (
        "Please send a nearby landmark, starting with ‘near’.",
        "Paas ka landmark ‘near’ ke saath bhejiye.",
        "पास की पहचान ‘near’ के साथ भेजें।",
        "அருகிலுள்ள அடையாளத்தை ‘near’ என்று தொடங்கி அனுப்புங்கள்.",
    ),
    "invalid_day": (
        "Choose a day from today through the next three days, excluding Sunday.",
        "Aaj se teen din tak ka din chunein, Sunday chhod kar.",
        "आज से तीन दिन के अंदर का दिन चुनें। रविवार उपलब्ध नहीं है।",
        "இன்று முதல் மூன்று நாட்களுக்குள் ஞாயிறு தவிர ஒரு நாளைத் தேர்ந்தெடுங்கள்.",
    ),
    "slot": (
        "Morning, afternoon or evening?",
        "Subah, dopahar ya shaam?",
        "सुबह, दोपहर या शाम?",
        "காலை, மதியம் அல்லது மாலை?",
    ),
    "day": (
        "Which delivery date?",
        "Kis din delivery chahiye?",
        "किस दिन डिलीवरी चाहिए?",
        "எந்த நாளில் வரலாம்?",
    ),
    "close_politely": (
        "I'll close this chat. The support desk can help if needed.",
        "Chat band kar rahe hain. Zaroorat ho toh support se sampark karein.",
        "बातचीत यहीं बंद करते हैं। ज़रूरत हो तो सहायता टीम से संपर्क करें।",
        "இந்த உரையாடலை முடிக்கிறேன். தேவைப்பட்டால் உதவிக் குழுவை அணுகுங்கள்.",
    ),
    "no_promise": (
        "I can’t offer refunds, discounts or free delivery. Would you prefer another attempt or a return?",
        "Refund, discount ya free delivery nahi de sakte. Dobara delivery ya wapas?",
        "रिफ़ंड, छूट या मुफ़्त डिलीवरी नहीं दे सकते। दोबारा डिलीवरी या वापसी?",
        "பணத்தைத் திருப்பித் தரவோ தள்ளுபடி அல்லது இலவச விநியோகம் வழங்கவோ முடியாது. மீண்டும் வரவா அல்லது திருப்பி அனுப்பவா?",
    ),
    "redirect": (
        "I can help with this delivery. What would you like to change?",
        "Main delivery mein madad kar sakta hoon. Kya badalna hai?",
        "मैं डिलीवरी में मदद कर सकता हूँ। क्या बदलना है?",
        "விநியோகம் தொடர்பாக உதவ முடியும். என்ன மாற்ற வேண்டும்?",
    ),
    "review": (
        "This needs a check by the delivery desk. No new change is confirmed.",
        "Team ko check karna hoga. Koi naya badlaav confirm nahi hua.",
        "टीम इसकी जाँच करेगी। किसी नए बदलाव की पुष्टि नहीं हुई है।",
        "குழு இதைச் சரிபார்க்க வேண்டும். புதிய மாற்றம் உறுதி செய்யப்படவில்லை.",
    ),
    "address_review": (
        "I’ve flagged your address request for support. The address hasn’t been changed. Please wait for a team member before sharing the new details.",
        "Address ki request support team ko bhej di hai. Address abhi badla nahi hai. Nayi details dene se pehle team ka wait karein.",
        "पता बदलने का अनुरोध सहायता टीम को भेज दिया है। पता अभी नहीं बदला है। नई जानकारी देने से पहले टीम के जवाब का इंतज़ार करें।",
        "முகவரி மாற்றக் கோரிக்கையை உதவிக் குழுவுக்கு அனுப்பியுள்ளேன். முகவரி இன்னும் மாறவில்லை. புதிய விவரங்களைப் பகிரும் முன் குழுவின் பதிலுக்குக் காத்திருக்கவும்.",
    ),
    "write_review": (
        "I couldn’t verify the delivery update. I’ve passed it to support for review. Please don’t submit it again.",
        "Delivery update verify nahi hua. Support team check karegi. Request dobara na bhejein.",
        "डिलीवरी बदलाव की पुष्टि नहीं हो सकी। सहायता टीम इसकी जाँच करेगी। अनुरोध दोबारा न भेजें।",
        "விநியோக மாற்றத்தை உறுதிப்படுத்த முடியவில்லை. உதவிக் குழு சரிபார்க்கும். மீண்டும் கோரிக்கை அனுப்ப வேண்டாம்.",
    ),
    "pending": (
        "We’ve noted your request. We’re checking the update.",
        "Request mil gayi. Team check kar rahi hai.",
        "अनुरोध मिल गया है। हम जाँच कर रहे हैं।",
        "கோரிக்கை பெறப்பட்டது. சரிபார்க்கிறோம்.",
    ),
    "reminder": (
        "Still need help with this delivery? Reply here.",
        "Delivery mein abhi bhi madad chahiye? Yahin reply karein.",
        "डिलीवरी में अभी भी मदद चाहिए? यहाँ जवाब दें।",
        "விநியோகத்திற்கு இன்னும் உதவி தேவையா? இங்கே பதிலளியுங்கள்.",
    ),
}


def say(lang, code, body=None):
    data = body or {}
    slot = data.get("slot")
    house = re.search(r"[0-9]+", data.get("line1", ""))
    return COPY[code][LANGS.index(lang)].format(
        alias=data.get("alias", ""),
        date=data.get("date", ""),
        slot=COPY[slot][LANGS.index(lang)] if slot else "",
        house="••" + house[0][-1:] if house else "••",
        pin=data.get("pincode", "")[-2:],
    )


def normal(value):
    return " ".join(
        "".join(c for c in unicodedata.normalize("NFKC", value) if unicodedata.category(c) != "Cf")
        .casefold()
        .split()
    ).strip(" .!।,?")


def language(value, prior="en"):
    if re.search("[஀-௿]", value):
        return "ta"
    if re.search("[ऀ-ॿ]", value):
        return "hi"
    if re.search(
        r"\b(hai|tha|thaam|haan|kal|parso|karo|bhej|bhai|nahi|bhi|chahiye|galat|kaun|mera|toh|kya)\b",
        value,
    ):
        return "hinglish"
    if len(value.split()) >= 4 and re.search(
        r"\b(the|please|would|want|deliver|my|could)\b", value
    ):
        return "en"
    return prior
