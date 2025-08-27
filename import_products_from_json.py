# import_products_from_json.py — надёжный импорт с порционностью/ретраями
import json, requests, os, sys, time
from math import ceil

SERVER_WEBHOOK = os.getenv("SERVER_WEBHOOK", "https://jqubiik.tw1.ru/rest/1/ndzsz118wm6kj6ik/")
JSON_PATH = "b24_products.json"
LOC_PROP_NAME = "LOCATIONS_TXT"   # множественное текстовое свойство

# Тюнинг без правки кода — через переменные окружения
VERIFY_SSL       = os.getenv("VERIFY_SSL", "true").lower() != "false"
IMPORT_LIMIT     = int(os.getenv("IMPORT_LIMIT", "0"))          # 0 = без ограничения
IMPORT_OFFSET    = int(os.getenv("IMPORT_OFFSET", "0"))
IMPORT_BATCH     = int(os.getenv("IMPORT_BATCH", "50"))         # сколько записей обрабатывать за «проход»
IMPORT_PAUSE_MS  = int(os.getenv("IMPORT_PAUSE_MS", "0"))       # пауза между запросами (мс)
FILL_XML_FROM_NAME = os.getenv("FILL_XML_FROM_NAME", "true").lower() == "true"

CONNECT_TIMEOUT  = int(os.getenv("CONNECT_TIMEOUT", "20"))
READ_TIMEOUT     = int(os.getenv("READ_TIMEOUT", "180"))
RETRIES          = int(os.getenv("RETRIES", "6"))

def call(method, payload=None):
    """REST вызов с ретраями и увеличенными таймаутами."""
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

def ensure_text_property():
    """Находит свойство LOCATIONS_TXT, если нет — создаёт (строка, множественное)."""
    props = call("crm.product.property.list") or []
    for p in props:
        if p.get("NAME","").upper() == LOC_PROP_NAME:
            return p["ID"]
    pid = call("crm.product.property.add", {"fields":{
        "NAME": LOC_PROP_NAME,
        "ACTIVE": "Y",
        "SORT": 500,
        "PROPERTY_TYPE": "S",  # строка
        "MULTIPLE": "Y"        # множественное
    }})
    return pid

def slug_from_name(name: str) -> str:
    """Генерирует предсказуемый XML_ID из имени (если в JSON пусто)."""
    s = "".join(ch if ch.isalnum() else "-" for ch in name.strip())
    s = "-".join(filter(None, s.split("-"))).lower()
    return f"name-{s}"[:255] if s else ""

def main():
    if "EXAMPLE" in SERVER_WEBHOOK:
        sys.exit("Set SERVER_WEBHOOK first, e.g.  set SERVER_WEBHOOK=https://jqubiik.tw1.ru/rest/1/ndzsz118wm6kj6ik/")

    # sanity check: лёгкий вызов, чтобы сразу понять доступность
    _ = call("crm.product.list", {"select":["ID"], "start":0})

    with open(JSON_PATH, "r", encoding="utf-8") as f:
        items = json.load(f)

    # Срез для теста
    if IMPORT_OFFSET or IMPORT_LIMIT:
        end = IMPORT_OFFSET + IMPORT_LIMIT if IMPORT_LIMIT > 0 else None
        items = items[IMPORT_OFFSET:end]

    total = len(items)
    if total == 0:
        print("Нет записей для импорта (проверь JSON/фильтры IMPORT_*).")
        return

    prop_id = ensure_text_property()
    pause = IMPORT_PAUSE_MS / 1000.0 if IMPORT_PAUSE_MS > 0 else 0.0

    print(f"REST OK. Будет импортировано: {total} позиций. "
          f"Пакет: {IMPORT_BATCH}, пауза: {pause}s, свойство: {LOC_PROP_NAME} (id={prop_id})")

    created = 0
    batches = ceil(total / max(1, IMPORT_BATCH))
    for b in range(batches):
        start = b * IMPORT_BATCH
        chunk = items[start:start+IMPORT_BATCH]
        for idx, it in enumerate(chunk, start=1):
            name = (it.get("NAME") or "").strip()
            if not name:
                continue

            xml_id = (it.get("XML_ID") or "").strip()
            if not xml_id and FILL_XML_FROM_NAME:
                xml_id = slug_from_name(name)

            fields = {
                "NAME": name,
                "PRICE": it.get("PRICE"),
                "CURRENCY_ID": it.get("CURRENCY_ID", "AED"),
                "MEASURE_CODE": it.get("MEASURE_CODE", "pcs"),
                "DESCRIPTION": it.get("DESCRIPTION", ""),
                "XML_ID": xml_id
            }

            locs = it.get("PROPERTIES", {}).get("LOCATIONS", []) or []
            if locs:
                fields[f"PROPERTY_{prop_id}"] = [str(v).strip() for v in locs if str(v).strip()]

            call("crm.product.add", {"fields": fields})
            created += 1

            if pause:
                time.sleep(pause)

            # прогресс каждые 10
            if created % 10 == 0:
                print(f"Импортировано: {created}/{total}")

        print(f"Пакет {b+1}/{batches} завершён. Всего импортировано: {created}/{total}")

    print(f"ГОТОВО. Импортировано товаров: {created} из {total}. LOCATIONS_TXT id={prop_id}")

if __name__ == "__main__":
    main()
