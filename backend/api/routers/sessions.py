from fastapi import APIRouter

from api import handlers

router = APIRouter()
router.add_api_route("/freechat/start", handlers.freechat_start, methods=["POST"])
router.add_api_route("/turn", handlers.turn, methods=["POST"])
router.add_api_route("/answer_user", handlers.answer_user, methods=["POST"])
router.add_api_route("/cancel", handlers.cancel_turn, methods=["POST"])
router.add_api_route("/confirm_write", handlers.confirm_write, methods=["POST"])
router.add_api_route("/revert", handlers.revert_writes, methods=["POST"])
router.add_api_route("/confirm_revert", handlers.confirm_revert, methods=["POST"])
router.add_api_route("/writes", handlers.list_writes, methods=["GET"])
router.add_api_route("/events/{task_id}", handlers.events_proxy, methods=["GET"])
router.add_api_websocket_route("/ws", handlers.events_socket)
router.add_api_route("/session/{task_id}", handlers.session_snapshot, methods=["GET"])
router.add_api_route("/cleanup/{task_id}", handlers.cleanup, methods=["POST"])
