# -*- coding: utf-8 -*-
"""Обработчик вызова GigaChat API: валидация ввода, промпт, ошибки.

UI-код не должен содержать логику запросов к модели — только вызовы функций
этого модуля. Секреты читаются из переменных окружения.
"""
import os
import time
from typing import Optional, Tuple

try:
    from gigachat import GigaChat
except ImportError:  # pragma: no cover
    GigaChat = None


try:
    from gigachat.exceptions import GigaChatException
except ImportError:  # pragma: no cover
    class GigaChatException:  # заглушка на случай других версий SDK
        pass

# --- Настройки ---
MAX_INPUT_LEN = 200        # порог "слишком длинного" ввода
MAX_RETRIES = 1            # максимум 1 повтор для 5xx/сети
RETRY_DELAY_SEC = 1.0

# --- Сообщения для пользователя (по одному короткому предложению) ---
MSG_EMPTY = "Напишите, что хотите приготовить."
MSG_TOO_LONG = "Слишком длинный текст — сократите или разбейте на части."
MSG_AUTH = "Не настроен доступ к сервису."
MSG_UNAVAILABLE = "Сервис временно недоступен. Попробуйте позже."
MSG_NETWORK = "Не удалось получить ответ. Попробуйте ещё раз."
MSG_EMPTY_ANSWER = "Пустой ответ модели. Попробуйте переформулировать вопрос."

FORMAT_STEPS = "Список + шаги"


class InputValidationError(ValueError):
    """Ошибка валидации пользовательского ввода (до вызова API)."""


def validate_input(dish: str) -> str:
    """Проверяет ввод до вызова API. Возвращает нормализованный текст.

    Бросает InputValidationError, если ввод пустой или слишком длинный.
    """
    text = (dish or "").strip()
    if not text:
        raise InputValidationError(MSG_EMPTY)
    if len(text) > MAX_INPUT_LEN:
        raise InputValidationError(MSG_TOO_LONG)
    return text


def _build_prompt(dish: str, people: int, with_steps: bool) -> str:
    """Формирует запрос так, чтобы people и формат управлялись явно."""
    prompt = (
        f'Составь список покупок для блюда: "{dish}".'
        f"\nКоличество человек: {people}.\n"
        "Требования к ответу:\n"
        "- только список продуктов, по одному продукту на строку;\n"
        "- формат строки: название продукта — количество (пример: Мука — 300 г);\n"
        "- без вступлений, пояснений и нумерации."
    )
    if with_steps:
        prompt += (
            "\nПосле списка добавь раздел 'Шаги приготовления': "
            "5-8 коротких шагов, по одному на строку, с номером."
        )
    return prompt


def _get_client() -> "GigaChat":
    """Создаёт клиент по переменным окружения. Секреты не хранятся в коде."""
    credentials = os.getenv("GIGACHAT_CREDENTIALS") or os.getenv("SBER_JWT")
    token = os.getenv("GIGACHAT_ACCESS_TOKEN")
    ca_bundle = os.path.join(os.path.dirname(__file__), "russian_root_ca.crt")
    if credentials:
        return GigaChat(
            credentials=credentials,
            model="GigaChat-2",
            verify_ssl_certs=True,
            ca_bundle_file=ca_bundle,
        )
    if token:
        return GigaChat(
            access_token=token,
            model="GigaChat-2",
            verify_ssl_certs=True,
            ca_bundle_file=ca_bundle,
        )
    # Нет ни одного способа авторизоваться — это ошибка конфигурации (4xx).
    raise RuntimeError("missing credentials")


def _call_model(client: "GigaChat", prompt: str):
    """Отправляет промпт в модель с учётом версии SDK.

    Новый SDK: client.chat.create(текст) со структурированным ответом.
    Старый SDK: client.chat(messages=[...]) с полем choices.
    """
    if hasattr(client.chat, "create"):
        return client.chat.create(prompt)
    return client.chat(messages=[{"role": "user", "content": prompt}])


def _extract_content(response) -> Optional[str]:
    """Достаёт текст ответа в формате нового или старого SDK."""
    try:
        text = response.messages[0].content[0].text
        if text:
            return text
    except (AttributeError, IndexError, TypeError):
        pass
    try:
        return response.choices[0].message.content
    except (AttributeError, IndexError):
        return None


def _extract_status(exc: Exception) -> Optional[int]:
    """Достаёт HTTP-статус из исключения SDK, если он там есть."""
    for attr in ("status_code", "status"):
        value = getattr(exc, attr, None)
        if isinstance(value, int):
            return value
    response = getattr(exc, "response", None)
    value = getattr(response, "status_code", None)
    if isinstance(value, int):
        return value
    return None


def _classify_error(exc: Exception) -> Tuple[str, bool]:
    """Классифицирует ошибку API. Возвращает (тип, можно_ли_повторить).

    network — таймаут/сеть или исключение SDK без статуса;
    server  — 5xx, сервис недоступен;
    client  — 4xx, доступ/настройка (без повторов).
    """
    status = _extract_status(exc)
    network_errors = (TimeoutError, ConnectionError, OSError)
    if isinstance(exc, network_errors):
        return "network", True
    if isinstance(exc, GigaChatException):
        if status is None:
            return "network", True
        if status >= 500:
            return "server", True
        return "client", False
    if status is not None and status >= 500:
        return "server", True
    if status is not None:
        return "client", False
    return "network", True


def generate_shopping_list(dish: str, people: str, answer_format: str) -> str:
    """Вход: dish, people, answer_format. Выход: строка результата или сообщение об ошибке.

    Ни при каких ошибках не пробрасывает исключение наружу (UI не увидит traceback)
    и не возвращает в сообщениях никаких деталей ответа API.
    """
    # 1. Валидация ввода до вызова API.
    try:
        text = validate_input(dish)
    except InputValidationError as err:
        return str(err)

    try:
        people_n = int(people)
    except (TypeError, ValueError):
        people_n = 2

    with_steps = answer_format == FORMAT_STEPS
    prompt = _build_prompt(text, people_n, with_steps)

    # 2. Вызов API с картой ошибок и максимум 1 повтором для 5xx/сети.
    last_message = MSG_NETWORK
    for attempt in range(MAX_RETRIES + 1):
        try:
            client = _get_client()
            response = _call_model(client, prompt)
            content = (_extract_content(response) or "").strip()
            if not content:
                return MSG_EMPTY_ANSWER
            return content
        except RuntimeError:
            # Нет учётных данных в переменных окружения — ошибка настройки.
            return MSG_AUTH
        except Exception as exc:  # noqa: BLE001 — осознанная защита UI от traceback
            kind, retryable = _classify_error(exc)
            if kind == "client":
                return MSG_AUTH
            if attempt < MAX_RETRIES and retryable:
                time.sleep(RETRY_DELAY_SEC)
                continue
            last_message = MSG_UNAVAILABLE if kind == "server" else MSG_NETWORK
    return last_message
