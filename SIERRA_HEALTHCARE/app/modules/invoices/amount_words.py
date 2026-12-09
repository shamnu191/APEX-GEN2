"""Exact bilingual monetary wording for saved invoice amounts.

The ERP stores three monetary decimal places. A fractional halala is expressed
explicitly rather than rounding the words to a different payable amount.
Arabic conversion uses a fresh converter because num2words' Arabic currency
converter mutates its own grammatical settings.
"""
from decimal import Decimal

from num2words import num2words
from num2words.lang_AR import Num2Word_AR


def _arabic_integer(number: int, *, feminine: bool = False) -> str:
    if number == 0:
        return "صفر"
    converter = Num2Word_AR()
    text = converter.to_cardinal(number).strip()
    # The generic cardinal uses the masculine noun agreement. Halala is female.
    if feminine and number < 100:
        female = {1: "واحدة", 2: "اثنتان", 3: "ثلاث", 4: "أربع", 5: "خمس",
                  6: "ست", 7: "سبع", 8: "ثمان", 9: "تسع", 10: "عشر",
                  11: "إحدى عشرة", 12: "اثنتا عشرة", 13: "ثلاث عشرة",
                  14: "أربع عشرة", 15: "خمس عشرة", 16: "ست عشرة",
                  17: "سبع عشرة", 18: "ثماني عشرة", 19: "تسع عشرة"}
        if number in female:
            return female[number]
        if number % 10:
            return female[number % 10] + " و" + _arabic_integer(number // 10 * 10)
    return text.replace(" و ", " و").replace("مائة", "مئة")


def _riyal_ar(number: int) -> str:
    if number == 0:
        return "صفر ريال سعودي"
    if number == 1:
        return "ريال سعودي واحد"
    if number == 2:
        return "ريالان سعوديان"
    tail = number % 100
    if tail in (1, 2):
        # One/two agree with the currency noun and follow it. Spell the
        # additive groups explicitly instead of the ungrammatical "واحد ريال".
        return _riyal_ar(number - tail) + " و" + _riyal_ar(tail)
    if 3 <= tail <= 10:
        suffix = "ريالات سعودية"
    elif 11 <= tail <= 99:
        suffix = "ريالاً سعودياً"
    else:
        suffix = "ريال سعودي"
    return _arabic_integer(number) + " " + suffix


def _halala_ar(number: int) -> str:
    if number == 1:
        return "هللة واحدة"
    if number == 2:
        return "هللتان"
    if number == 8:
        return "ثماني هللات"
    return _arabic_integer(number, feminine=True) + (" هللات" if 3 <= number <= 10 else " هللة")


def amount_in_words(value: Decimal | None, currency: str = "SAR") -> tuple[str, str]:
    if value is None:
        return "Not recorded", "غير مسجل"
    value = Decimal(str(value))
    if not value.is_finite() or value < 0:
        raise ValueError("Invalid invoice amount.")
    # Never convert a Decimal to binary float or silently round a saved amount.
    scaled = value * 1000
    if scaled != scaled.to_integral_value():
        raise ValueError("Invoice amounts require at most three decimal places.")
    whole, fraction = divmod(int(scaled), 1000)
    halalas, tenth = divmod(fraction, 10)
    if str(currency).upper() != "SAR":
        code = str(currency).upper()
        en = num2words(whole, lang="en") + " " + code
        ar = _arabic_integer(whole) + " " + code
        if fraction:
            en += " and " + num2words(fraction, lang="en") + " thousandths of " + code
            ar += " و" + _arabic_integer(fraction) + " من ألف " + code
        return en[:1].upper() + en[1:] + ".", ar + "."
    en_parts = [num2words(whole, lang="en") + (" Saudi riyal" if whole == 1 else " Saudi riyals")]
    ar_parts = [_riyal_ar(whole)]
    if halalas:
        en_parts.append(num2words(halalas, lang="en") + (" halala" if halalas == 1 else " halalas"))
        ar_parts.append(_halala_ar(halalas))
    if tenth:
        en_parts.append(num2words(tenth, lang="en") + (" tenth of a halala" if tenth == 1 else " tenths of a halala"))
        ar_parts.append("جزء واحد من عشرة من هللة" if tenth == 1 else
                        "جزآن من عشرة من هللة" if tenth == 2 else
                        _arabic_integer(tenth) + " أجزاء من عشرة من هللة")
    en = " and ".join(en_parts)
    return en[:1].upper() + en[1:] + ".", " و".join(ar_parts) + "."
