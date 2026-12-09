"""Canonical Healthcare invoice seller, approved in the 0296 invoice reference.

This legal identity is independent of product Supplier Master records. Changes
to it require the same controlled application update as other official artwork.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class InvoiceCompany:
    name_en: str
    name_ar: str
    address_en: str
    address_ar: str
    city_en: str
    city_ar: str
    vat_number: str
    declaration_en: str
    declaration_ar: str


HEALTHCARE_INVOICE_COMPANY = InvoiceCompany(
    name_en="Alasgmary Trading Company",
    name_ar="شركة الأسمقري التجارية",
    address_en="Prince Abdulaziz Ibn Musaid Ibn Jalawi, Al Murabba, Al Akhawain Building, 6th Floor, Riyadh 12612.",
    address_ar="شارع الأمير عبد العزيز بن مساعد بن جلوي، حي المربع، عمارة الأخوين، الدور السادس، الرياض ١٢٦١٢",
    city_en="Riyadh",
    city_ar="الرياض",
    vat_number="311024994300003",
    declaration_en="We declare that this invoice shows the actual price of the goods described and that all particulars are true and correct.",
    declaration_ar="نقر بأن الفاتورة توضح السعر الفعلي للبضائع المذكورة وأن جميع البيانات صحيحة.",
)
