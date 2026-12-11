
import base64
import copy
import json
import logging
import time

from datetime import datetime


ENGINE = None
BASELINE = {}


def configure(engine):
    global ENGINE
    ENGINE = engine


def deep_copy(value):
    return copy.deepcopy(value)


def parse_json_state(response):
    if response.status_code == 404:
        return {
            "signals": {},
            "tracked_signals": {},
        }, None

    response.raise_for_status()

    data = response.json()

    raw = base64.b64decode(
        data["content"]
    ).decode("utf-8")

    state = json.loads(raw)

    if not isinstance(state, dict):
        raise RuntimeError(
            "GitHub state formati noto'g'ri"
        )

    state.setdefault("signals", {})
    state.setdefault("tracked_signals", {})

    if not isinstance(state["signals"], dict):
        raise RuntimeError(
            "signals formati noto'g'ri"
        )

    if not isinstance(state["tracked_signals"], dict):
        raise RuntimeError(
            "tracked_signals formati noto'g'ri"
        )

    return state, data.get("sha")


def fetch_latest_state():
    response = ENGINE.session.get(
        ENGINE.state_url(),
        headers=ENGINE.github_headers(),
        params={
            "ref": ENGINE.BRANCH
        },
        timeout=25
    )

    return parse_json_state(response)


def load_state():
    global BASELINE

    state, sha = fetch_latest_state()

    BASELINE = deep_copy(state)

    logging.info(
        "State yuklandi. SHA=%s",
        sha
    )

    return state, sha


def parse_signature_time(value):
    if not value:
        return 0

    try:
        timestamp = str(value).rsplit("_", 1)[0]

        dt = datetime.fromisoformat(
            timestamp.replace("Z", "+00:00")
        )

        return dt.timestamp()

    except Exception:
        return 0


def merge_delivery_records(remote, local):
    if not isinstance(remote, dict):
        return deep_copy(local)

    if not isinstance(local, dict):
        return deep_copy(remote)

    if remote.get("signature") != local.get("signature"):

        remote_time = parse_signature_time(
            remote.get("signature")
        )

        local_time = parse_signature_time(
            local.get("signature")
        )

        newer = (
            local
            if local_time > remote_time
            else remote
        )

        return deep_copy(newer)

    result = deep_copy(remote)

    for field in (
        "target_users",
        "delivered_to",
    ):
        result[field] = sorted(set(
            str(x)
            for x in (
                remote.get(field, [])
                + local.get(field, [])
            )
        ))

    return result


def merge_tracked_records(remote, local):
    if not isinstance(remote, dict):
        return deep_copy(local)

    if not isinstance(local, dict):
        return deep_copy(remote)

    result = deep_copy(remote)

    for key, value in local.items():

        if key in (
            "delivered_to",
            "hit_tps",
            "notified_to",
        ):
            result[key] = sorted(set(
                remote.get(key, [])
                + value
            ))

        elif key == "tp_notified_to":

            combined = {}

            old = remote.get(key, {})
            new = value or {}

            for event in set(old) | set(new):

                combined[event] = sorted(set(
                    old.get(event, [])
                    + new.get(event, [])
                ))

            result[key] = combined

        elif key == "status":

            old_status = remote.get("status", "OPEN")
            new_status = value

            terminal = (
                "SL_HIT",
                "AMBIGUOUS",
                "TP1_HIT",
                "TP2_HIT",
                "TP3_HIT",
            )

            if old_status in terminal:
                result[key] = old_status

            elif new_status in terminal:
                result[key] = new_status

            else:
                result[key] = new_status

        elif key == "result_candle_time":

            old_time = remote.get(key)
            new_time = value

            if old_time and new_time:
                result[key] = min(
                    old_time,
                    new_time
                )
            else:
                result[key] = old_time or new_time

        else:
            result[key] = deep_copy(value)

    return result


def merge_states(base, local, remote):
    merged = deep_copy(remote)

    merged.setdefault("signals", {})
    merged.setdefault("tracked_signals", {})

    for section in (
        "signals",
        "tracked_signals",
    ):

        base_items = base.get(section, {})
        local_items = local.get(section, {})
        remote_items = remote.get(section, {})

        target = merged[section]

        for key, local_value in local_items.items():

            base_value = base_items.get(key)

            # Lokal o'zgarish bo'lmagan.
            if local_value == base_value:
                continue

            remote_value = remote_items.get(key)

            if remote_value == base_value:
                target[key] = deep_copy(local_value)

            elif section == "signals":
                target[key] = merge_delivery_records(
                    remote_value,
                    local_value
                )

            else:
                target[key] = merge_tracked_records(
                    remote_value,
                    local_value
                )

    return merged


def put_state(state, sha):
    raw = json.dumps(
        state,
        ensure_ascii=False,
        indent=2
    ).encode("utf-8")

    payload = {
        "message": "Update Forex V4 state safely",
        "content": base64.b64encode(
            raw
        ).decode("utf-8"),
        "branch": ENGINE.BRANCH,
    }

    if sha:
        payload["sha"] = sha

    response = ENGINE.session.put(
        ENGINE.state_url(),
        headers=ENGINE.github_headers(),
        json=payload,
        timeout=30
    )

    if response.status_code in (409, 422):
        return None

    response.raise_for_status()

    result = response.json()

    return (
        result.get("content") or {}
    ).get("sha", sha)


def save_state(state, sha):
    global BASELINE

    local = deep_copy(state)

    current_sha = sha

    for attempt in range(1, 7):

        try:
            new_sha = put_state(
                local,
                current_sha
            )

            if new_sha is not None:

                BASELINE = deep_copy(local)

                logging.info(
                    "GitHub state saqlandi. "
                    "Urinish=%s SHA=%s",
                    attempt,
                    new_sha
                )

                return new_sha

        except Exception:
            logging.exception(
                "State saqlash xatosi. Urinish=%s",
                attempt
            )

            if attempt == 6:
                raise

        # 409 bo'lsa, eng yangi state qayta olinadi.
        latest, latest_sha = fetch_latest_state()

        local = merge_states(
            BASELINE,
            local,
            latest
        )

        current_sha = latest_sha

        logging.warning(
            "GitHub state conflict. "
            "Yangilangan state birlashtirildi. "
            "Urinish=%s",
            attempt
        )

        time.sleep(min(attempt * 2, 10))

    raise RuntimeError(
        "GitHub state 6 urinishdan keyin ham saqlanmadi"
    )
