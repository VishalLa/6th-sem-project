from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from database.session import DatabaseManager
from database.tables.run_data import Transaction
from database.tables.storage import RAGMessage, RAGSession
from service.chatbot_service.vector_store import VectorStore


class ChatbotManagementService:
    def __init__(self, db_manager: DatabaseManager) -> None:
        self.db_manager = db_manager
        self.vector_store = VectorStore(db_manager)

    def session_history(self, tenant_id: str, session_id: str) -> dict[str, Any]:
        def load(db: Session) -> dict[str, Any] | None:
            session = db.scalar(select(RAGSession).where(
                RAGSession.session_id == session_id,
                RAGSession.tenant_user_id == tenant_id,
                RAGSession.title != "__tenant_vector_index__",
            ))
            if session is None:
                return None
            
            messages = db.scalars(
                select(RAGMessage).where(RAGMessage.session_id == session_id)
                .order_by(RAGMessage.id)
            ).all()
            
            return {
                "session_id": session_id,
                "interaction_count": len(messages) // 2,
                "interactions": [{
                    "role": item.role, 
                    "content": item.content, 
                    "created_at": item.created_at.isoformat()
                }
                for item in messages],
            }
            
        result = self.db_manager.run(load)
        if result is None:
            raise ValueError("Chat session not found")
        
        return result


    def reset_session(self, tenant_id: str, session_id: str) -> None:
        def clear(db: Session) -> bool:
            session = db.scalar(select(RAGSession).where(
                RAGSession.session_id == session_id,
                RAGSession.tenant_user_id == tenant_id,
                RAGSession.title != "__tenant_vector_index__",
            ))
            
            if session is None:
                return False
            
            db.query(RAGMessage).filter(
                RAGMessage.session_id == session_id
            ).delete(synchronize_session=False)
            return True
        
        if not self.db_manager.run(clear):
            raise ValueError("Chat session not found")


    def dataset_info(self, tenant_id: str) -> dict[str, Any]:
        def load(db: Session) -> dict[str, Any]:
            count = db.scalar(select(func.count(Transaction.id)).where(
                Transaction.tenant_user_id == tenant_id
            )) or 0
            amount = db.execute(select(
                func.min(Transaction.amount), func.max(Transaction.amount),
                func.avg(Transaction.amount), func.sum(Transaction.amount),
            ).where(Transaction.tenant_user_id == tenant_id)).one()
            
            return {
                "rows": int(count),
                "amount_stats": {
                    "min": amount[0], 
                    "max": amount[1], 
                    "avg": amount[2], 
                    "total": amount[3]
                },
            }
            
        info = self.db_manager.run(load)
        info["amount_stats"] = {
            key: float(value) if value is not None else None
            for key, value in info["amount_stats"].items()
        }
        return info

    def index_stats(self, tenant_id: str) -> dict[str, Any] | None:
        return self.vector_store.get_index_stats(tenant_id)

    def delete_index(self, tenant_id: str) -> bool:
        return self.vector_store.delete_index(tenant_id)
