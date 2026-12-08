import bcrypt
from sqlalchemy import Boolean, Column, Date, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, index=True, nullable=False)
    email = Column(String(100), unique=True, index=True, nullable=False)
    password = Column(String(200), nullable=False)
    is_admin = Column(Boolean, default=False)
    telegram_chat_id = Column(String(50), unique=True, nullable=True)
    telegram_link_code = Column(String(12), unique=True, index=True, nullable=True)

    # Зв'язки
    rental_requests = relationship(
        "RentalRequest", foreign_keys="RentalRequest.user_id", back_populates="user"
    )
    assigned_requests = relationship(
        "RentalRequest", foreign_keys="RentalRequest.admin_id", back_populates="admin"
    )
    responses = relationship("AdminResponse", back_populates="admin")

    def set_password(self, raw_password: str):
        hashed = bcrypt.hashpw(raw_password.encode("utf-8"), bcrypt.gensalt())
        self.password = hashed.decode("utf-8")

    def verify_password(self, raw_password: str) -> bool:
        return bcrypt.checkpw(raw_password.encode("utf-8"), self.password.encode("utf-8"))


class GearItem(Base):
    __tablename__ = "gear_items"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(150), nullable=False)
    category = Column(String(100), nullable=False)
    description = Column(Text, nullable=True)
    price_per_day = Column(Float, nullable=False)
    image_url = Column(String(255), nullable=True)
    is_available = Column(Boolean, default=True)

    requests = relationship("RentalRequest", back_populates="gear")


class RentalRequest(Base):
    __tablename__ = "rental_requests"

    id = Column(Integer, primary_key=True, index=True)
    request_number = Column(String(30), unique=True, index=True, nullable=False)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    total_price = Column(Float, nullable=False)
    comment = Column(Text, nullable=True)
    photo_url = Column(String(255), nullable=True)
    status = Column(String(50), default="чекає на обробку")
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    gear_id = Column(Integer, ForeignKey("gear_items.id"), nullable=False)
    admin_id = Column(Integer, ForeignKey("users.id"), nullable=True)

    user = relationship("User", foreign_keys=[user_id], back_populates="rental_requests")
    admin = relationship("User", foreign_keys=[admin_id], back_populates="assigned_requests")
    gear = relationship("GearItem", back_populates="requests")

    responses = relationship("AdminResponse", back_populates="request", cascade="all, delete-orphan")
    ticket = relationship(
        "RentalTicket", back_populates="request", uselist=False, cascade="all, delete-orphan"
    )


class AdminResponse(Base):
    __tablename__ = "admin_responses"

    id = Column(Integer, primary_key=True, index=True)
    message = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    admin_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    request_id = Column(Integer, ForeignKey("rental_requests.id"), nullable=False)

    admin = relationship("User", back_populates="responses")
    request = relationship("RentalRequest", back_populates="responses")


class RentalTicket(Base):
    __tablename__ = "rental_tickets"

    id = Column(Integer, primary_key=True, index=True)
    condition_report = Column(Text, nullable=False)
    warranty_terms = Column(Text, nullable=False)
    completed_at = Column(DateTime(timezone=True), server_default=func.now())

    request_id = Column(Integer, ForeignKey("rental_requests.id"), unique=True, nullable=False)

    request = relationship("RentalRequest", back_populates="ticket")