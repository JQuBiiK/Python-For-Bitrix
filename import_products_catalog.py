# import_products_catalog.py — импорт в НОВЫЙ каталог с созданием SKU по локациям
import json, os, sys, time
import requests
from math import ceil

SERVER_WEBHOOK = os.getenv("SERVER_WEBHOOK", "https://jqubiik.tw1.ru/rest/1/ndzsz118wm6kj6ik/")
JSON_PATH      = "b24_products.json"

# Тюнинг
VERIFY_SSL      = os.getenv("VERIFY_SSL", "true").lower() != "false"
IMPORT_LIMIT    = int(os.getenv("IMPORT_LIMIT", "0"))      # 0 = все
IMPORT_OFFSET   = int(os.getenv("IMPORT_OFFSET", "0"))
BATCH_HINT      = int(os.getenv("IMPORT_BATCH", "50"))
CONNECT_TIMEOUT = int(os.getenv("CONNECT_TIMEOUT", "20"))
READ_TIMEOUT    = int(os.getenv("READ_TIMEOUT", "180"))
RETRIES         = int(os.getenv("RETRIES", "6"))
PAUSE_MS        = int(os.getenv("IMPORT_PAUSE_MS", "150"))  # небольшая пауза между вызовами

def call(method, payload=None):
    url = SERVER_WEBHOOK + method
    for i in range(RETRIES):
        try:
            r = requests.post(
                url,
                json=payload or {},
                timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
                verify=VERIFY_SSL
            )
            if r.status_code in (429, 503, 520, 524):
                time.sleep(2 ** i); continue
            r.raise_for_status()
            data = r.json()
            if "error" in data:
                if data["error"] in ("QUERY_LIMIT_EXCEEDED", "TEMPORARY_UNAVAILABLE"):
                    time.sleep(2 ** i); continue
                raise RuntimeError(f"{method}: {data}")
            return data.get("result")
        except requests.exceptions.ReadTimeout:
            if i == RETRIES - 1: raise
            time.sleep(2 ** i)
        except requests.RequestException:
            if i == RETRIES - 1: raise
            time.sleep(2 ** i)
    raise RuntimeError(f"{method}: too many retries")

def ensure_catalog_api():
    """Проверяем, доступен ли новый каталог."""
    try:
        _ = call("catalog.product.list", {"select":["id"], "start":0})
        return True
    except Exception as e:
        raise SystemExit(
            "Похоже, на портале недоступен REST нового каталога (catalog.*).\n"
            "Проверь версию/модуль. Временно можно грузить через crm.product.*, но UI будет отличаться.\n"
            f"Ошибка: {e}"
        )

def create_base_product(name: str, description: str, measure_code: str = "pcs"):
    """
    Создаёт базовый товар (product). В новом каталоге есть типы товара.
    Будем использовать 'product'/'service' через поле 'type' если поддерживается.
    """
    fields = {
        "name": name,
        # в разных сборках поля называются чуть по-разному; description подхватывается как 'detailText' или 'description'
        "description": description or "",
        # единица измерения на базовом товаре обычно не критична, но добавим:
        "measure": {"code": measure_code}
    }
    res = call("catalog.product.add", {"fields": fields})
    # В ряде версий result может быть числом или объектом с id
    if isinstance(res, dict) and "id" in res:
        return int(res["id"])
    return int(res)

def create_sku(parent_product_id: int, name: str, price: float, currency: str = "AED", measure_code: str = "pcs"):
    """
    Создаёт SKU (offer) у базового товара.
    В разных версиях встречается метод catalog.product.offer.add (или catalog.offer.add).
    Используем catalog.product.offer.add; если вернёт ошибку method not found — сообщаем явно.
    """
    fields = {
        "productId": parent_product_id,  # ссылка на базовый товар
        "name": name,
        "price": {"price": price or 0.0, "currency": currency},
        "measure": {"code": measure_code}
    }
    try:
        res = call("catalog.product.offer.add", {"fields": fields})
    except Exception as e:
        raise SystemExit(
            "Метод catalog.product.offer.add недоступен на сервере. "
            "Нужно включить новый каталог (SKU) в установке, либо обновить ядро.\n"
            f"Ошибка: {e}"
        )
    if isinstance(res, dict) and "id" in res:
        return int(res["id"])
    return int(res)

def main():
    if "EXAMPLE" in SERVER_WEBHOOK:
        sys.exit("Set SERVER_WEBHOOK first, e.g.  set SERVER_WEBHOOK=https://jqubiik.tw1.ru/rest/1/ndzsz118wm6kj6ik/")

    # sanity-check нового каталога
    ensure_catalog_api()

    # читаем json
    with open(JSON_PATH, "r", encoding="utf-8") as f:
        items = json.load(f)

    # срез для теста
    if IMPORT_OFFSET or IMPORT_LIMIT:
        end = IMPORT_OFFSET + IMPORT_LIMIT if IMPORT_LIMIT > 0 else None
        items = items[IMPORT_OFFSET:end]

    total = len(items)
    if total == 0:
        print("Нет записей для импорта (проверь JSON/фильтры IMPORT_*).")
        return

    pause = PAUSE_MS / 1000.0 if PAUSE_MS > 0 else 0.0
    print(f"Каталог API OK. Будет импортировано: {total}. Пауза: {pause}s")

    created_products = 0
    created_offers   = 0

    batches = ceil(total / max(1, BATCH_HINT))
    for b in range(batches):
        chunk = items[b*BATCH_HINT : (b+1)*BATCH_HINT]
        for it in chunk:
            base_name = (it.get("NAME") or "").strip()
            if not base_name:
                continue
            desc = it.get("DESCRIPTION","") or ""
            price = it.get("PRICE")
            currency = it.get("CURRENCY_ID","AED")
            measure  = it.get("MEASURE_CODE","pcs")
            locs = it.get("PROPERTIES",{}).get("LOCATIONS",[]) or []

            # 1) создаём БАЗОВЫЙ ТОВАР
            product_id = create_base_product(base_name, desc, measure)
            created_products += 1
            if pause: time.sleep(pause)

            # 2) создаём SKU по локациям
            if not locs:
                # хотя бы один SKU без локации
                offer_name = base_name
                _ = create_sku(product_id, offer_name, price, currency, measure)
                created_offers += 1
                if pause: time.sleep(pause)
            else:
                for loc in locs:
                    offer_name = f"{base_name} ({loc})"
                    _ = create_sku(product_id, offer_name, price, currency, measure)
                    created_offers += 1
                    if pause: time.sleep(pause)

            if (created_products % 5) == 0:
                print(f"Создано товаров: {created_products}, SKU: {created_offers}")

        print(f"Пакет {b+1}/{batches} завершён. Итого: товаров {created_products}, SKU {created_offers}")

    print(f"ГОТОВО. Создано базовых товаров: {created_products}, SKU (вариаций): {created_offers}")

if __name__ == "__main__":
    main()
