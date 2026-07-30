from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from app.api.deps import get_current_user
from app.models.user import User
from app.schemas.listing import ListingGenerateRequest, ListingGenerateResponse, ListingKeywordPreview
from app.services.listing_service import generate_listing, parse_keywords_from_text, parse_keywords_from_xlsx

router = APIRouter(prefix='/listing', tags=['listing'])


@router.post('/keywords/preview', response_model=ListingKeywordPreview)
async def preview_keywords(
    _: Annotated[User, Depends(get_current_user)],
    file: UploadFile = File(...),
) -> ListingKeywordPreview:
    content = await file.read()
    filename = (file.filename or '').lower()
    content_type = (file.content_type or '').lower()

    if filename.endswith('.xlsx') or 'spreadsheetml' in content_type:
        keywords, total_rows = parse_keywords_from_xlsx(content)
    else:
        text = content.decode('utf-8-sig', errors='ignore')
        keywords, total_rows = parse_keywords_from_text(text)

    return ListingKeywordPreview(keywords=keywords, total_rows=total_rows, unique_count=len(keywords))


@router.post('/generate', response_model=ListingGenerateResponse)
def create_listing(
    body: ListingGenerateRequest,
    _: Annotated[User, Depends(get_current_user)],
) -> ListingGenerateResponse:
    return generate_listing(body)
