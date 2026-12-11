"""
WebSocket endpoint สำหรับ push ANPR event real-time
ต้องส่ง token เป็น query param: /ws?token=<jwt>
"""
import logging
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from app.services.auth import decode_token
from app.services.ws_manager import ws_manager

logger = logging.getLogger(__name__)
router = APIRouter()


@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    # ตรวจ token จาก query string
    token = ws.query_params.get("token")
    if not token:
        await ws.close(code=status.WS_1008_POLICY_VIOLATION, reason="missing token")
        return
    try:
        decode_token(token)
    except Exception:
        await ws.close(code=status.WS_1008_POLICY_VIOLATION, reason="invalid token")
        return

    await ws_manager.connect(ws)
    try:
        while True:
            msg = await ws.receive_text()
            if msg == "ping":
                await ws.send_text("pong")
    except WebSocketDisconnect:
        await ws_manager.disconnect(ws)
    except Exception as e:
        logger.warning("WS error: %s", e)
        await ws_manager.disconnect(ws)
