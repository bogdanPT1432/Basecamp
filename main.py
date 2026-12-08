import asyncio
import os
import secrets
import string
import uuid
from contextlib import asynccontextmanager, suppress
from datetime import date, datetime, timezone
from pathlib import Path

import redis.asyncio as aioredis
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from auth import (
    TOKEN_EXPIRE_HOURS,
    create_access_token,
    get_current_user,
    require_admin,
    require_user,
)
from database import Base, async_session, engine, get_session
from models import AdminResponse, GearItem, RentalRequest, RentalTicket, User
from tg_bot import send_msg, start as start_tg_bot, stop as stop_tg_bot

load_dotenv()

UPLOAD_DIR = Path("static/uploads")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
ALLOWED_CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp"}
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
ALLOWED_STATUSES = {"чекає на обробку", "в обробці", "завершений"}

REVIEWS: list[dict] = []


def generate_link_code(length: int = 6) -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


async def notify_user_tg(user_id: int, text: str) -> None:
    with suppress(Exception):
        async with async_session() as session:
            result = await session.execute(select(User).where(User.id == user_id))
            user = result.scalar_one_or_none()
            if user and user.telegram_chat_id:
                await send_msg(user.telegram_chat_id, text)


async def user_has_completed_request(session: AsyncSession, user_id: int) -> bool:
    stmt = select(RentalRequest.id).where(
        RentalRequest.user_id == user_id,
        RentalRequest.status == "завершений",
    )
    result = await session.execute(stmt)
    return result.first() is not None


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    redis_url = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0").strip()
    redis_client = aioredis.from_url(redis_url, decode_responses=True)
    try:
        await redis_client.ping()
        app.state.redis = redis_client
    except Exception:
        app.state.redis = None

    admin_username = os.getenv("ADMIN_USERNAME", "MRPBodya1432").strip()
    admin_email = os.getenv("ADMIN_EMAIL", "mrpbodya1432@basecamp.local").strip()
    admin_password = os.getenv("ADMIN_PASSWORD", "12052010")

    async with async_session() as session:
        result = await session.execute(select(User).where(User.username == admin_username))
        custom_admin = result.scalar_one_or_none()
        if custom_admin:
            custom_admin.email = admin_email
            custom_admin.is_admin = True
            custom_admin.set_password(admin_password)
        else:
            custom_admin = User(username=admin_username, email=admin_email, is_admin=True)
            custom_admin.set_password(admin_password)
            session.add(custom_admin)

        gear_result = await session.execute(select(GearItem))
        if not gear_result.scalars().first():
            starter_gear = [
                GearItem(
                    name="Намет BaseCamp Trek 2P",
                    category="Намети",
                    description="Двомісний легкий намет для гір і кемпінгу, водостійкість 3000 мм.",
                    price_per_day=350.0,
                    is_available=True,
                ),
                GearItem(
                    name="Спальник Comfort -5°C",
                    category="Спальники",
                    description="Теплий спальний мішок для прохолодних ночей у Карпатах.",
                    price_per_day=180.0,
                    is_available=True,
                ),
                GearItem(
                    name="Газовий пальник JetFlame",
                    category="Пальники",
                    description="Компактний пальник під різьбовий балон із п'єзопідпалом.",
                    price_per_day=120.0,
                    is_available=True,
                ),
                GearItem(
                    name="Зарядна станція PowerCamp 600",
                    category="Електроніка",
                    description="Портативна станція для живлення ноутбука, ліхтарів і дронів у таборі.",
                    price_per_day=500.0,
                    is_available=True,
                ),
                GearItem(
                    name="Рюкзак AlpinePack 65L",
                    category="Рюкзаки",
                    description="Анатомічний трекінговий рюкзак із регульованою спинкою та рейнкавером.",
                    price_per_day=220.0,
                    is_available=True,
                ),
                GearItem(
                    name="Надувний каремат ThermoPad R4.5",
                    category="Спальники",
                    description="Теплий каремат для всесезонних ночівель на нерівному рельєфі.",
                    price_per_day=150.0,
                    is_available=True,
                ),
                GearItem(
                    name="Налобний ліхтар TrailBeam 400",
                    category="Електроніка",
                    description="Потужний ліхтар із червоним режимом, USB-C зарядкою та захистом IPX6.",
                    price_per_day=90.0,
                    is_available=True,
                ),
                GearItem(
                    name="Система приготування їжі CookBoil 1.0L",
                    category="Пальники",
                    description="Компактний казанок із теплообмінником для швидкого кип'ятіння води в горах.",
                    price_per_day=160.0,
                    is_available=True,
                ),
            ]
            session.add_all(starter_gear)

        await session.commit()

    bot_task: asyncio.Task | None = None
    if os.getenv("BOT_TOKEN", "").strip():
        bot_task = asyncio.create_task(start_tg_bot())

    yield

    if bot_task is not None:
        with suppress(Exception):
            await stop_tg_bot()
        bot_task.cancel()
        with suppress(asyncio.CancelledError):
            await bot_task

    if app.state.redis is not None:
        await app.state.redis.aclose()


app = FastAPI(title="BaseCamp API", lifespan=lifespan)

app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")


@app.exception_handler(404)
async def not_found_handler(request: Request, exc: HTTPException):
    return templates.TemplateResponse(
        request,
        "404.html",
        {"detail": exc.detail or "Сторінку не знайдено"},
        status_code=404,
    )


@app.exception_handler(500)
async def server_error_handler(request: Request, exc: Exception):
    return templates.TemplateResponse(
        request,
        "500.html",
        {"detail": "Внутрішня помилка сервера"},
        status_code=500,
    )


@app.get("/", response_class=HTMLResponse)
async def home(
    request: Request,
    user: User | None = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    message: str | None = None,
):
    result = await session.execute(select(GearItem).order_by(GearItem.id))
    gear_items = result.scalars().all()
    return templates.TemplateResponse(
        request,
        "index.html",
        {"user": user, "gear_items": gear_items, "message": message},
    )


@app.get("/rent/{gear_id}", response_class=HTMLResponse)
async def rent_form_page(
    gear_id: int,
    request: Request,
    user: User = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    error: str | None = None,
):
    result = await session.execute(select(GearItem).where(GearItem.id == gear_id))
    gear = result.scalar_one_or_none()
    if not gear:
        return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

    return templates.TemplateResponse(
        request,
        "rent_form.html",
        {"user": user, "gear": gear, "error": error, "today": date.today().isoformat()},
    )


@app.post("/rent/{gear_id}")
async def create_rental_request(
    gear_id: int,
    request: Request,
    start_date: date = Form(...),
    end_date: date = Form(...),
    comment: str = Form(""),
    photo: UploadFile | None = File(default=None),
    user: User = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    result = await session.execute(select(GearItem).where(GearItem.id == gear_id))
    gear = result.scalar_one_or_none()
    if not gear:
        return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

    if end_date < start_date:
        return templates.TemplateResponse(
            request,
            "rent_form.html",
            {
                "user": user,
                "gear": gear,
                "error": "Дата завершення оренди не може бути раніше дати початку.",
                "today": date.today().isoformat(),
            },
        )

    photo_url = None
    if photo and photo.filename:
        ext = os.path.splitext(photo.filename)[1].lower()
        content = await photo.read()
        if ext not in ALLOWED_EXTENSIONS or photo.content_type not in ALLOWED_CONTENT_TYPES:
            return templates.TemplateResponse(
                request,
                "rent_form.html",
                {
                    "user": user,
                    "gear": gear,
                    "error": "Дозволені лише зображення форматів JPG, JPEG, PNG або WEBP.",
                    "today": date.today().isoformat(),
                },
            )
        if len(content) > MAX_UPLOAD_BYTES:
            return templates.TemplateResponse(
                request,
                "rent_form.html",
                {
                    "user": user,
                    "gear": gear,
                    "error": "Розмір зображення не повинен перевищувати 5 МБ.",
                    "today": date.today().isoformat(),
                },
            )
        filename = f"{uuid.uuid4().hex}{ext}"
        file_path = UPLOAD_DIR / filename
        file_path.write_bytes(content)
        photo_url = f"/static/uploads/{filename}"

    days = (end_date - start_date).days + 1
    total_price = round(days * gear.price_per_day, 2)
    request_number = f"BC-{uuid.uuid4().hex[:6].upper()}"

    new_request = RentalRequest(
        request_number=request_number,
        start_date=start_date,
        end_date=end_date,
        total_price=total_price,
        comment=comment.strip() or None,
        photo_url=photo_url,
        status="чекає на обробку",
        user_id=user.id,
        gear_id=gear.id,
    )
    session.add(new_request)
    await session.commit()

    return RedirectResponse(
        url=f"/profile?message=Заявку {request_number} створено! Сума: {total_price} грн",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.get("/profile", response_class=HTMLResponse)
async def user_profile(
    request: Request,
    user: User = Depends(require_user),
    session: AsyncSession = Depends(get_session),
    message: str | None = None,
):
    stmt = (
        select(RentalRequest)
        .where(RentalRequest.user_id == user.id)
        .options(
            selectinload(RentalRequest.gear),
            selectinload(RentalRequest.responses).selectinload(AdminResponse.admin),
            selectinload(RentalRequest.ticket),
        )
        .order_by(RentalRequest.id.desc())
    )
    result = await session.execute(stmt)
    requests_list = result.scalars().all()

    bot_username = os.getenv("BOT_USERNAME", "").strip().lstrip("@")

    return templates.TemplateResponse(
        request,
        "profile.html",
        {
            "user": user,
            "requests": requests_list,
            "message": message,
            "bot_username": bot_username,
        },
    )


@app.post("/profile/regenerate-code")
async def regenerate_tg_code(
    user: User = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    result = await session.execute(select(User).where(User.id == user.id))
    db_user = result.scalar_one()
    db_user.telegram_link_code = generate_link_code(6)
    await session.commit()
    return RedirectResponse(
        url="/profile?message=Новий 6-символьний код прив'язки згенеровано",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.get("/reviews", response_class=HTMLResponse)
async def reviews_page(
    request: Request,
    user: User | None = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    message: str | None = None,
    error: str | None = None,
):
    can_write = False
    if user is not None:
        can_write = await user_has_completed_request(session, user.id)

    return templates.TemplateResponse(
        request,
        "reviews.html",
        {
            "user": user,
            "reviews": list(reversed(REVIEWS)),
            "can_write": can_write,
            "message": message,
            "error": error,
        },
    )


@app.post("/reviews")
async def create_review(
    request: Request,
    rating: int = Form(5),
    comment: str = Form(...),
    user: User = Depends(require_user),
    session: AsyncSession = Depends(get_session),
):
    if not await user_has_completed_request(session, user.id):
        return RedirectResponse(
            url="/reviews?error=Залишити відгук можуть лише користувачі із завершеною заявкою",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    cleaned = comment.strip()
    safe_rating = max(1, min(5, rating))
    if not cleaned:
        return RedirectResponse(
            url="/reviews?error=Текст відгуку не може бути порожнім",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    REVIEWS.append(
        {
            "author": user.username,
            "rating": safe_rating,
            "comment": cleaned,
            "created_at": datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M"),
        }
    )

    return RedirectResponse(
        url="/reviews?message=Дякуємо! Відгук додано",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.get("/admin", response_class=HTMLResponse)
async def admin_panel(
    request: Request,
    admin_user: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    message: str | None = None,
    error: str | None = None,
):
    stmt = (
        select(RentalRequest)
        .options(
            selectinload(RentalRequest.user),
            selectinload(RentalRequest.gear),
            selectinload(RentalRequest.responses).selectinload(AdminResponse.admin),
            selectinload(RentalRequest.ticket),
        )
        .order_by(RentalRequest.id.desc())
    )
    result = await session.execute(stmt)
    all_requests = result.scalars().all()

    total_count = len(all_requests)
    pending_count = sum(1 for r in all_requests if r.status == "чекає на обробку")
    in_progress_count = sum(1 for r in all_requests if r.status == "в обробці")
    completed_count = sum(1 for r in all_requests if r.status == "завершений")
    total_revenue = round(sum(r.total_price for r in all_requests), 2)

    return templates.TemplateResponse(
        request,
        "admin.html",
        {
            "user": admin_user,
            "requests": all_requests,
            "message": message,
            "error": error,
            "stats": {
                "total": total_count,
                "pending": pending_count,
                "in_progress": in_progress_count,
                "completed": completed_count,
                "revenue": total_revenue,
            },
        },
    )


@app.get("/admin/stats", response_class=HTMLResponse)
async def admin_stats(
    request: Request,
    admin_user: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    stmt = (
        select(RentalRequest)
        .options(selectinload(RentalRequest.ticket))
        .order_by(RentalRequest.id.desc())
    )
    result = await session.execute(stmt)
    all_requests = result.scalars().all()

    active_count = sum(1 for r in all_requests if r.status != "завершений")
    by_status = {
        "чекає на обробку": sum(1 for r in all_requests if r.status == "чекає на обробку"),
        "в обробці": sum(1 for r in all_requests if r.status == "в обробці"),
        "завершений": sum(1 for r in all_requests if r.status == "завершений"),
    }

    durations_seconds: list[float] = []
    for req in all_requests:
        if req.status == "завершений" and req.created_at and req.ticket and req.ticket.completed_at:
            start_dt = (
                req.created_at
                if req.created_at.tzinfo
                else req.created_at.replace(tzinfo=timezone.utc)
            )
            end_dt = (
                req.ticket.completed_at
                if req.ticket.completed_at.tzinfo
                else req.ticket.completed_at.replace(tzinfo=timezone.utc)
            )
            diff = (end_dt - start_dt).total_seconds()
            if diff >= 0:
                durations_seconds.append(diff)

    avg_hours = (
        round((sum(durations_seconds) / len(durations_seconds)) / 3600, 2)
        if durations_seconds
        else None
    )

    return templates.TemplateResponse(
        request,
        "admin_stats.html",
        {
            "user": admin_user,
            "active_count": active_count,
            "by_status": by_status,
            "completed_with_tickets": len(durations_seconds),
            "avg_hours": avg_hours,
        },
    )


@app.post("/admin/requests/{request_id}/status")
async def update_request_status(
    request_id: int,
    new_status: str = Form(...),
    admin_user: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    if new_status not in ALLOWED_STATUSES:
        return RedirectResponse(
            url="/admin?error=Неприпустимий статус заявки",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    result = await session.execute(select(RentalRequest).where(RentalRequest.id == request_id))
    rental_req = result.scalar_one_or_none()
    if not rental_req:
        raise HTTPException(status_code=404, detail="Заявку не знайдено")

    rental_req.status = new_status
    rental_req.admin_id = admin_user.id
    await session.commit()

    await notify_user_tg(
        rental_req.user_id,
        f"Заявка {rental_req.request_number} змінила статус на «{new_status}».",
    )

    return RedirectResponse(
        url=f"/admin?message=Статус заявки {rental_req.request_number} змінено на «{new_status}»",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.post("/admin/requests/{request_id}/respond")
async def add_admin_response(
    request_id: int,
    message_text: str = Form(...),
    admin_user: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    cleaned = message_text.strip()
    if not cleaned:
        return RedirectResponse(
            url="/admin?error=Текст відповіді не може бути порожнім",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    result = await session.execute(select(RentalRequest).where(RentalRequest.id == request_id))
    rental_req = result.scalar_one_or_none()
    if not rental_req:
        raise HTTPException(status_code=404, detail="Заявку не знайдено")

    response_obj = AdminResponse(
        message=cleaned,
        admin_id=admin_user.id,
        request_id=rental_req.id,
    )
    rental_req.admin_id = admin_user.id
    if rental_req.status == "чекає на обробку":
        rental_req.status = "в обробці"

    session.add(response_obj)
    await session.commit()

    await notify_user_tg(
        rental_req.user_id,
        f"Нова відповідь адміністратора до заявки {rental_req.request_number}:\n{cleaned}",
    )

    return RedirectResponse(
        url=f"/admin?message=Відповідь додано до заявки {rental_req.request_number}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.post("/admin/requests/{request_id}/complete")
async def complete_request_with_ticket(
    request_id: int,
    condition_report: str = Form(...),
    warranty_terms: str = Form(...),
    admin_user: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    report_clean = condition_report.strip()
    warranty_clean = warranty_terms.strip()
    if not report_clean or not warranty_clean:
        return RedirectResponse(
            url="/admin?error=Заповніть стан спорядження та умови талона перед завершенням",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    stmt = (
        select(RentalRequest)
        .where(RentalRequest.id == request_id)
        .options(selectinload(RentalRequest.ticket))
    )
    result = await session.execute(stmt)
    rental_req = result.scalar_one_or_none()
    if not rental_req:
        raise HTTPException(status_code=404, detail="Заявку не знайдено")

    if not rental_req.ticket:
        ticket = RentalTicket(
            condition_report=report_clean,
            warranty_terms=warranty_clean,
            request_id=rental_req.id,
        )
        session.add(ticket)
    else:
        rental_req.ticket.condition_report = report_clean
        rental_req.ticket.warranty_terms = warranty_clean

    rental_req.status = "завершений"
    rental_req.admin_id = admin_user.id
    await session.commit()

    await notify_user_tg(
        rental_req.user_id,
        f"Заявку {rental_req.request_number} завершено! Талон доступний у твоєму профілі на сайті.",
    )

    return RedirectResponse(
        url=f"/admin?message=Заявку {rental_req.request_number} завершено, талон сформовано",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.post("/admin/requests/{request_id}/delete")
async def delete_request(
    request_id: int,
    admin_user: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    result = await session.execute(select(RentalRequest).where(RentalRequest.id == request_id))
    rental_req = result.scalar_one_or_none()
    if not rental_req:
        raise HTTPException(status_code=404, detail="Заявку не знайдено")

    req_num = rental_req.request_number
    await session.delete(rental_req)
    await session.commit()

    return RedirectResponse(
        url=f"/admin?message=Заявку {req_num} видалено",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.get("/register", response_class=HTMLResponse)
async def register_page(request: Request, user: User | None = Depends(get_current_user)):
    return templates.TemplateResponse(request, "register.html", {"user": user})


@app.post("/register", response_class=HTMLResponse)
async def register_user(
    request: Request,
    username: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    session: AsyncSession = Depends(get_session),
):
    clean_username = username.strip()
    clean_email = email.strip()
    if len(clean_username) < 3 or len(password) < 6:
        return templates.TemplateResponse(
            request,
            "register.html",
            {
                "user": None,
                "error": "Логін має містити мінімум 3 символи, а пароль — мінімум 6 символів",
            },
        )

    link_code = generate_link_code(6)
    new_user = User(
        username=clean_username,
        email=clean_email,
        is_admin=False,
        telegram_link_code=link_code,
    )
    new_user.set_password(password)
    session.add(new_user)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        return templates.TemplateResponse(
            request,
            "register.html",
            {"user": None, "error": "Користувач із таким логіном або email вже існує"},
        )

    bot_username = os.getenv("BOT_USERNAME", "").strip().lstrip("@")
    return templates.TemplateResponse(
        request,
        "register.html",
        {
            "user": None,
            "message": "Акаунт створено! Тепер можеш увійти або одразу прив'язати Telegram-бота.",
            "telegram_link_code": link_code,
            "bot_username": bot_username,
        },
    )


@app.get("/login", response_class=HTMLResponse)
async def login_page(
    request: Request,
    error: str | None = None,
    message: str | None = None,
    user: User | None = Depends(get_current_user),
):
    return templates.TemplateResponse(
        request, "login.html", {"user": user, "error": error, "message": message}
    )


@app.post("/login")
async def login_user(
    username: str = Form(...),
    password: str = Form(...),
    session: AsyncSession = Depends(get_session),
):
    result = await session.execute(select(User).where(User.username == username.strip()))
    user = result.scalar_one_or_none()

    if not user or not user.verify_password(password):
        return RedirectResponse(
            url="/login?error=Невірний логін або пароль",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    token = create_access_token(user_id=user.id, is_admin=user.is_admin)
    response = RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        max_age=60 * 60 * TOKEN_EXPIRE_HOURS,
        samesite="lax",
    )
    return response


@app.post("/logout")
async def logout_user():
    response = RedirectResponse(
        url="/login?message=Ви вийшли з системи", status_code=status.HTTP_303_SEE_OTHER
    )
    response.delete_cookie("access_token")
    return response


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)