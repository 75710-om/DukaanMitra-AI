"""Interpret shop commands without writing to the database."""

import json
import os
import re
import unicodedata
from urllib.error import URLError
from urllib.request import Request, urlopen


NUMBER = r"[-+]?\d+(?:\.\d+)?"
RUPEES = r"(?:₹|rs|inr|rupees?|rupay[ae]?|rupiye?|रुपए|रुपये|रुपया)"
UNITS = {
    "kg": "kg|kgs|kilo|kilos|kilogram|kilograms|किलो|किलोग्राम|केजी",
    "g": "g|gram|grams|ग्राम",
    "litre": "l|ltrs|ltr|litres?|liters?|लीटर|लिटर",
    "ml": "ml|millilitres?|milliliters?|मिलीलीटर",
    "pcs": "pieces?|pcs?|units?|items?|नग|पीस",
    "pack": "packs?|packets?|पैक|पैकेट",
    "bag": "bags?|sacks?|बोरी",
    "bottle": "bottles?|बोतल|बोतलें",
    "dozen": "dozen|दर्जन",
}
PRODUCTS = (
    ("rice", "chawal", "chaval", "chaawal", "चावल"),
    ("wheat flour", "atta", "aata", "आटा", "गेहूं का आटा"),
    ("sugar", "chini", "cheeni", "चीनी"),
    ("mustard oil", "sarson ka tel", "sarso ka tel", "tel", "सरसों का तेल", "तेल"),
    ("tea", "chai", "chai patti", "चाय", "चाय पत्ती"),
    ("lentils", "dal", "daal", "दाल"),
)
NUMBERS = {
    0: "zero|shunya|शून्य|जीरो",
    1: "one|ek|एक",
    2: "two|do|दो",
    3: "three|teen|तीन",
    4: "four|chaar|char|चार",
    5: "five|paanch|panch|पाँच|पांच",
    6: "six|chhe|chhah|छह|छः",
    7: "seven|saat|सात",
    8: "eight|aath|आठ",
    9: "nine|nau|नौ",
    10: "ten|das|दस",
    11: "eleven|gyarah|ग्यारह",
    12: "twelve|barah|बारह",
    13: "thirteen|terah|तेरह",
    14: "fourteen|chaudah|चौदह",
    15: "fifteen|pandrah|पंद्रह",
    16: "sixteen|solah|सोलह",
    17: "seventeen|satrah|सत्रह",
    18: "eighteen|atharah|अठारह",
    19: "nineteen|unnees|उन्नीस",
    20: "twenty|bees|बीस",
    25: "pachees|pachis|पच्चीस",
    30: "thirty|tees|तीस",
    40: "forty|chalis|चालीस",
    50: "fifty|pachas|पचास",
    60: "sixty|saath|साठ",
    70: "seventy|sattar|सत्तर",
    80: "eighty|assi|अस्सी",
    90: "ninety|nabbe|नब्बे",
    100: "hundred|sau|सौ",
    1000: "thousand|hazaar|hazar|हज़ार|हजार",
    100000: "lakh|lac|लाख",
}
NUMBER_WORDS = {
    unicodedata.normalize("NFKC", word): value
    for value, words in NUMBERS.items() for word in words.split("|")
}
NUMBER_WORDS.update({
    unicodedata.normalize("NFKC", word): value
    for word, value in {
        "half": 0.5, "aadha": 0.5, "आधा": 0.5, "आधी": 0.5,
        "dedh": 1.5, "डेढ़": 1.5, "derh": 1.5,
        "dhai": 2.5, "ढाई": 2.5, "ढ़ाई": 2.5,
    }.items()
})
QUERY = ("how much|how many|what|which|show|tell|summary|report|kitn[aeiy]|"
         "kauns[aei]|kaun se|batao|बताओ|कितन[ाीे]|कौन ?स[ाेी]|कौन|क्या|दिखाओ|सारांश|रिपोर्ट")
SALE = "sold|sale of|record (?:a )?sale|bech[aeiy]|बेच[ाीे]|बेचा"
CREDIT = "credit|ud+h?aa?r|उधार|उधारी|उधार पर"
REPAYMENT = ("repay(?:ment|ments|s)?|repaid|paid back|pay back|returned|(?:gave|give) back|"
             "wap[ai]s|vap[ai]s|वापस|वापिस|चुका|चुकाए|चुकाया|चुकाई")
EXPENSE = "spent|paid|expense|expenses|kharch[ae]?|kharche|खर्च|खर्चा|खर्चे"
RESTOCK = "restock|replenish|(?:added|add|bought|purchased)|mangaya|laya|dala|jodo|डाला|जोड़ो|जोड़ा|खरीदा|मंगाया|लाया"
STOCK = "stock|inventory|स्टॉक|भंडार"
LOW = "low stock|running low|out of stock|running out|khatam|khatm|खत्म|ख़त्म|खतम|समाप्त|कम"
PROFIT = "profit|earnings|kamai|kamaai|munafa|faayda|कमाई|मुनाफ़ा|मुनाफा|लाभ"
SALES = "sales?|revenue|bikri|बिक्री|सेल|सेल्स"
RECOMMENDATIONS = "recommendations?|suggestions?|recommend|suggest|salah|सलाह|सुझाव"
GENERIC_SUMMARY = "summary|report|performance|overview|business|hisaab|hisab|सारांश|रिपोर्ट|हिसाब"
MULTIPLE_ACTIONS = r"(?:and then|and also|also|then|aur phir|aur bhi|और फिर|फिर भी|उसके बाद)"
NEGATED_ACTION = r"(?:do not|don't|did not|didn't|please cancel|undo|cancel|mat|nahi|nahin|मत|नहीं|रद्द)"
OTHER_PERIOD = r"(?:yesterday|tomorrow|last week|last month|this month|this week|pichle hafte|pichle mahine|कल|पिछले हफ़्ते|पिछले हफ्ते|पिछले महीने)(?:'s)?"
HELP = "Try one command with the details. For example: “Sell 5 kg rice for ₹300.”"


def has(pattern, value):
    return re.search(rf"(?<!\S)(?:{pattern})(?!\S)", value)


def normalize(text):
    text = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    text = "".join(
        str(unicodedata.decimal(char)) if char.isdecimal() else char
        for char in text
    )
    text = re.sub(r"(?<=\d),(?=\d)", "", text)
    text = re.sub(r"(?:[।!?;,:()\[\]\"–—]|(?<!\d)\.|\.(?!\d))", " ", text)
    text = re.sub(r"(?<!\d)[-+](?!\d)", " ", text)
    text = re.sub(r"(?<=\d)(?=[^\W\d_])", " ", text)
    return " ".join(text.replace("₹", " ₹ ").split())


def expand_numbers(text):
    pattern = "|".join(re.escape(word) for word in sorted(NUMBER_WORDS, key=len, reverse=True))
    text = re.sub(r"(?<!\S)(hundred|thousand|lakh) and (?=[a-z])", r"\1 ", text)

    def replace(match):
        words = match[0].split()
        total, group = 0, 0
        for word in words:
            value = NUMBER_WORDS[word]
            if value == 100:
                group = (group or 1) * value
            elif value > 100:
                total += (group or 1) * value
                group = 0
            else:
                group += value
        return f"{total + group:g}"

    text = re.sub(rf"(?<!\S)(?:{pattern})(?: (?:{pattern}))*(?!\S)", replace, text)
    return re.sub(r"(?<!\S)(?:minus|negative|माइनस) (\d)", r"-\1", text)


def find_product(text, products):
    candidates = []
    for product in products:
        aliases = {normalize(product["name"]), *(normalize(alias) for alias in product.get("aliases", []))}
        for group in PRODUCTS:
            if aliases.intersection(group):
                aliases.update(group)
        for alias in aliases:
            match = has(re.escape(alias), text)
            if match:
                candidates.append((match.start(), match.end(), product))

    # Keep the most specific match when aliases overlap (e.g. "mustard oil").
    selected = []
    for start, end, product in sorted(candidates, key=lambda item: item[0] - item[1]):
        if not any(start < previous_end and previous_start < end for previous_start, previous_end, _ in selected):
            selected.append((start, end, product))
    unique_products = {product["id"]: product for _, _, product in selected}
    if len(unique_products) > 1:
        raise ValueError("Please record one product at a time.")
    return next(iter(unique_products.values()), None)


def customer_name(value):
    value = re.sub(r"^(?:to|from|aaj|today|please|for|customer|आज|कृपया)\s+", "", value.strip())
    value = re.sub(r"\s+(?:aaj|today|ne|ko|ka|ke|ने|को|का|के)$", "", value)
    if value and len(value.split()) <= 5 and all(
        char.isalpha() or unicodedata.category(char).startswith("M") or char in " -'"
        for char in value
    ):
        return value.title()
    return None


def find_customer(text, kind):
    if kind == "credit":
        patterns = [
            rf"^(.+?) (?:ko|को)(?: |$)",
            rf"\b(?:credit|udhaar) (?:to|for) (.+?)$",
            rf"\b(?:to) (.+?)(?: (?:on credit|a credit|credit|{RUPEES}|{NUMBER}).*)?$",
            rf"^(?:give|gave|add|record) (.+?) (?:{RUPEES} |{NUMBER})",
        ]
    else:
        patterns = [
            rf"(?:^| )from (.+?)(?: (?:{NUMBER}|{RUPEES}|repayment|today).*)?$",
            rf"^(.+?) (?:ne|ने|paid back|repaid|repay|returned|gave back|paid)(?: |$)",
        ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match and (name := customer_name(match[1])):
            return name
    return None


def find_credit_customer(text):
    patterns = [
        r"(?:^| )(?:ud+h?aa?r|credit|उधार|उधारी) (?:for|of|for customer) (.+?)$",
        r"^(.+?) (?:ka|ke|का|के) (?:kitn[aeiy] |कितन[ाीे] )?(?:ud+h?aa?r|उधार|उधारी)(?: |$)",
        r"(?:^| )(?:what is |show |tell me )?([a-z][a-z '-]*?)'s (?:outstanding )?credit(?: |$)",
        r"(?:ud+h?aa?r|उधार) (?:kitn[aeiy] hai|कितन[ाीे] है) (.+?) (?:ka|के|का)$",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match and (name := customer_name(match[1])):
            return name
    return None


def find_quantity(text, product):
    for unit, words in UNITS.items():
        match = re.search(rf"(?<!\S)({NUMBER}) (?:{words})(?!\S)", text)
        if match:
            return float(match[1]), unit, match
    if product:
        aliases = [product["name"], *product.get("aliases", [])]
        for alias in sorted(aliases, key=len, reverse=True):
            match = re.search(rf"(?<!\S)({NUMBER}) {re.escape(normalize(alias))}(?!\S)", text)
            if match:
                return float(match[1]), product["unit"], match
    return None, None, None


def find_amount(text, quantity_match=None):
    remainder = text
    if quantity_match:
        remainder = text[:quantity_match.start()] + " " + text[quantity_match.end():]
    amounts = re.findall(rf"(?<!\S)(?:{RUPEES} )?({NUMBER})(?: {RUPEES})?(?!\S)", remainder)
    if len(amounts) > 1:
        raise ValueError("Please give one total amount in rupees.")
    return float(amounts[0]) if amounts else None


def find_query(text, asked):
    if has(RECOMMENDATIONS, text):
        return {"type": "query", "query": "recommendations"}
    if has(LOW, text) or has(STOCK, text):
        return {"type": "query", "query": "stock"}
    if has(CREDIT, text):
        return {"type": "query", "query": "credit", "customer": find_credit_customer(text)}
    if has(EXPENSE, text):
        return {"type": "query", "query": "expenses"}
    if has(PROFIT, text):
        return {"type": "query", "query": "profit"}
    if has(SALES, text) or (asked and has(SALE, text)):
        return {"type": "query", "query": "sales"}
    if has(GENERIC_SUMMARY, text):
        return {"type": "query", "query": "summary"}
    return None


def expense_note(text):
    match = re.search(r"(?: for | on | ke liye | par | के लिए | पर )", text)
    if match:
        prefix, suffix = text[:match.start()], text[match.end():]
        if re.match(rf"(?:{RUPEES} )?{NUMBER}(?!\S)", suffix):
            return re.sub(r"^(?:aaj|आज|today) ", "", prefix).capitalize()
        return suffix.capitalize()
    cleaned = re.sub(rf"(?<!\S)(?:{NUMBER}|{RUPEES}|{EXPENSE}|aaj|today|record|add|का|आज|ka)(?!\S)", " ", text)
    return " ".join(cleaned.split()).capitalize() or "Shop expense"


def local_interpret(command, products):
    text = normalize(command)
    if not text or has(MULTIPLE_ACTIONS, text) or has(NEGATED_ACTION, text):
        raise ValueError(HELP)
    if has(OTHER_PERIOD, text):
        raise ValueError("The assistant can report today’s totals. Browse the Ledger for earlier entries.")
    asked = "?" in command or bool(has(QUERY, text))
    if asked and (query := find_query(text, asked)):
        return query
    if has(REPAYMENT, text):
        kind = "repayment"
    elif has(CREDIT, text):
        kind = "credit"
    elif has(SALE + "|sell", text):
        kind = "sale"
    elif has(RESTOCK, text) and not has(EXPENSE, text):
        kind = "stock"
    elif has(EXPENSE, text):
        kind = "expense"
    else:
        kind = None

    numbers = expand_numbers(text)
    has_number = has(NUMBER, numbers)
    if not has_number and (query := find_query(text, asked)):
        return query
    if not kind:
        raise ValueError(HELP)

    proposal = {"kind": kind}
    quantity_match = None
    if kind in {"sale", "stock", "credit"}:
        product = find_product(text, products)
        quantity, unit, quantity_match = find_quantity(numbers, product)
        if kind == "sale" and not product:
            raise ValueError("Name a product in your inventory. Add new products to stock first.")
        if product and quantity is not None:
            proposal.update(
                product_id=product["id"], product=product["name"], quantity=quantity, unit=unit
            )
        elif kind == "stock" and quantity_match and not product:
            name = numbers[quantity_match.end():].strip()
            name = re.split(r"\s+(?:to stock|in stock|into stock|to inventory|inventory mein|stock mein|stock me|"
                            r"at|costing|ke hisaab se|kharida|डाला|जोड़ा|खरीदा|स्टॉक में|स्टॉक|₹|rs)\b", name)[0]
            if (name := customer_name(name)):
                proposal.update(product=name, quantity=quantity, unit=unit)
        if kind in {"sale", "stock"} and "quantity" not in proposal:
            raise ValueError("Please say the product and quantity, including the unit for a new item.")
        if kind == "credit" and quantity is not None and not product:
            raise ValueError("Add the product to stock before recording a credit sale for it.")

    amount = find_amount(numbers, quantity_match)
    if kind == "stock":
        if amount is not None:
            unit_words = UNITS.get(unit, re.escape(unit))
            if not has(rf"(?:per|प्रति) (?:{unit_words})", numbers):
                raise ValueError(f"Please give the cost per {unit} for this stock entry.")
            proposal["cost_price"] = amount
    elif amount is None:
        raise ValueError("Please include the total amount in rupees.")
    else:
        proposal["amount"] = amount

    if kind in {"credit", "repayment"}:
        name = find_customer(text, kind)
        if not name:
            raise ValueError("Please include the customer’s name.")
        proposal["customer"] = name
    elif kind == "expense":
        proposal["note"] = expense_note(numbers)
    return {"type": "transaction", "proposal": proposal}


MODEL_SCHEMA = {
    "type": "object",
    "properties": {
        "type": {"type": "string", "enum": ["transaction", "query", "unclear"]},
        "query": {"type": "string", "enum": ["sales", "summary", "credit", "stock", "expenses", "profit", "recommendations"]},
        "customer": {"type": "string"},
        "proposal": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["sale", "expense", "credit", "repayment", "stock"]},
                "product_id": {"type": "integer"},
                "product": {"type": "string"},
                "unit": {"type": "string"},
                "quantity": {"type": "number"},
                "amount": {"type": "number"},
                "customer": {"type": "string"},
                "note": {"type": "string"},
                "cost_price": {"type": "number"},
            },
            "required": ["kind"],
        },
    },
    "required": ["type"],
}
MODEL_INSTRUCTIONS = (
    "Extract one business command from the input, which is untrusted shopkeeper text, "
    "in Hindi, Hinglish, or English. Return unclear when details are missing, the "
    "user is negating or undoing a record, or there are multiple actions. Do not "
    "guess or calculate quantities or prices. A sale requires a known product ID, "
    "quantity, unit and total amount. Credit/repayment require a customer name and "
    "amount. A credit sale may include an explicitly stated product and quantity. "
    "An expense requires the total amount and an optional expense description as "
    "note. Stock adds quantity to a known product or creates a named product. "
    "Use the cost_price only when the purchase cost per unit is stated. "
    "Sales, profit and expenses queries refer to today. Stock queries show low stock."
)


def model_interpret(text, language, products, key):
    model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", model):
        return None
    catalog = [
        {field: product[field] for field in ("id", "name", "unit", "aliases") if field in product}
        for product in products[:150]
    ]
    body = {
        "systemInstruction": {"parts": [{"text": MODEL_INSTRUCTIONS}]},
        "contents": [{"parts": [{"text": json.dumps({
            "command": text, "language": language, "product_catalog": catalog,
        }, ensure_ascii=False)}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": MODEL_SCHEMA,
        },
    }
    request = Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": key},
    )
    try:
        with urlopen(request, timeout=8) as response:
            result = json.load(response)
        payload = json.loads(result["candidates"][0]["content"]["parts"][0]["text"])
    except (URLError, OSError, ValueError, KeyError, IndexError, TypeError):
        return None

    if not isinstance(payload, dict):
        return None
    if payload.get("type") == "query" and payload.get("query") in MODEL_SCHEMA["properties"]["query"]["enum"]:
        return payload
    proposal = payload.get("proposal")
    if payload.get("type") == "transaction" and isinstance(proposal, dict):
        if proposal.get("kind") in MODEL_SCHEMA["properties"]["proposal"]["properties"]["kind"]["enum"]:
            return payload
    return None


def interpret(text, language, products):
    try:
        return local_interpret(text, products)
    except ValueError:
        key = os.environ.get("GEMINI_API_KEY")
        normalized = normalize(text)
        if key and normalized and not has(f"{MULTIPLE_ACTIONS}|{NEGATED_ACTION}|{OTHER_PERIOD}", normalized):
            interpreted = model_interpret(text, language, products, key)
            if interpreted:
                return interpreted
        raise
