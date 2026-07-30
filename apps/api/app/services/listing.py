import csv
import io
import re
from uuid import uuid4

from app.schemas.listing import ListingGenerateRequest, ListingGenerateResponse, ListingResult

_KEYWORD_SPLIT_PATTERN = re.compile(r"[,;，；\n\r\t]+")
_SPACE_PATTERN = re.compile(r"\s+")


def normalize_keyword(value: str) -> str:
    return _SPACE_PATTERN.sub(" ", value.strip().lower())


def clean_keywords(values: list[str]) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for value in values:
        keyword = normalize_keyword(value)
        if not keyword or keyword in seen:
            continue
        seen.add(keyword)
        cleaned.append(keyword)
    return cleaned


def parse_keywords_from_text(content: str) -> tuple[list[str], int]:
    keywords: list[str] = []
    total_rows = 0

    try:
        reader = csv.DictReader(io.StringIO(content))
        if reader.fieldnames:
            preferred_fields = ["keyword", "keywords", "关键词", "search term", "search_term"]
            field_map = {field.lower().strip(): field for field in reader.fieldnames if field}
            selected_field = next((field_map[name] for name in preferred_fields if name in field_map), None)
            if selected_field is None:
                selected_field = reader.fieldnames[0]
            for row in reader:
                total_rows += 1
                value = row.get(selected_field, "")
                keywords.extend(_KEYWORD_SPLIT_PATTERN.split(value))
            return clean_keywords(keywords), total_rows
    except csv.Error:
        pass

    raw_items = _KEYWORD_SPLIT_PATTERN.split(content)
    keywords = clean_keywords(raw_items)
    total_rows = len([item for item in raw_items if item.strip()])
    return keywords, total_rows


def generate_listing(body: ListingGenerateRequest) -> ListingGenerateResponse:
    keywords = clean_keywords(body.keywords)
    top_keywords = keywords[:12]
    product_name = body.product_name.strip()
    brand_prefix = f"{body.brand.strip()} " if body.brand else ""
    market = body.market.upper().strip() or "US"

    title_parts = [brand_prefix + product_name]
    title_parts.extend(top_keywords[:4])
    title = " | ".join(dict.fromkeys(part for part in title_parts if part))[:190]

    selling_points = [point.strip() for point in body.selling_points if point.strip()]
    if not selling_points:
        selling_points = [
            "Designed for everyday Amazon shoppers with reliable performance.",
            "Built around high-intent search keywords for better listing relevance.",
            "Easy to understand benefits help customers make purchase decisions quickly.",
        ]

    bullets: list[str] = []
    for index in range(5):
        point = selling_points[index % len(selling_points)]
        keyword = top_keywords[index % len(top_keywords)] if top_keywords else product_name
        bullets.append(f"{point} Ideal for customers searching for {keyword} in the {market} marketplace.")

    description = (
        f"Upgrade your product page with {product_name}. This draft listing combines the product's core benefits "
        f"with cleaned keyword signals, helping operators review title, bullets, description, and backend search terms "
        f"before final publishing on Amazon {market}."
    )
    search_terms = " ".join(top_keywords[:20])[:240]

    return ListingGenerateResponse(
        task_id=str(uuid4()),
        status="draft_generated",
        result=ListingResult(
            title=title,
            bullet_points=bullets,
            description=description,
            search_terms=search_terms,
            used_keywords=top_keywords,
        ),
    )
