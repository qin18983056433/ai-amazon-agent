from __future__ import annotations

import logging

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from app.core.security import decode_token
from app.db.session import SessionLocal
from app.models.user import User
from app.services.product_analytics import module_for_api_path, record_module_usage

logger = logging.getLogger(__name__)


class UsageTrackingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        module_key = module_for_api_path(request.url.path)
        authorization = request.headers.get('authorization', '')
        if not module_key or not authorization.lower().startswith('bearer '):
            return response

        decoded = decode_token(authorization[7:].strip())
        if decoded is None:
            return response
        username, session_token = decoded
        db = SessionLocal()
        try:
            user = db.query(User).filter(User.username == username, User.is_active.is_(True)).first()
            if user is None or (user.current_session_token and user.current_session_token != session_token):
                return response
            succeeded = response.status_code < 400
            record_module_usage(
                db,
                user_id=user.id,
                module_key=module_key,
                api_requests=1,
                api_successes=1 if succeeded else 0,
                api_failures=0 if succeeded else 1,
            )
            db.commit()
        except Exception:
            db.rollback()
            logger.warning('usage_tracking_failed path=%s', request.url.path, exc_info=True)
        finally:
            db.close()
        return response
