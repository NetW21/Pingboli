import re
import time
from typing import Any, Dict, List, Optional, Tuple

from backend.tools import ToolExecutor, detect_language_badge


def _extract_device(text: str) -> str:
    low = text.lower()
    if "forti" in low or "fg" in low:
        return "Fortigate-01"
    if "check" in low or "cp" in low:
        return "Checkpoint-02"
    if "f5" in low or "lb" in low:
        return "F5-LB-01"
    if "core" in low or "sw" in low or "switch" in low:
        return "Core-SW-03"
    return ""


def _extract_interface(text: str) -> str:
    m = re.search(r"\b(port\d+|wan\d+|eth\d+|te\d+/\d+/\d+|gi\d+/\d+/\d+|1\.\d+|mgmt)\b", text, re.IGNORECASE)
    return m.group(1) if m else ""


def _extract_priority(text: str) -> Optional[str]:
    m = re.search(r"\bP([1-4])\b", text, re.IGNORECASE)
    if m:
        return f"P{m.group(1)}"
    return None


def _extract_ticket_id(text: str) -> str:
    m_inc = re.search(r"\bINC-(\d+)\b", text, re.IGNORECASE)
    if m_inc:
        return f"INC-{m_inc.group(1)}"
    m_sn = re.search(r"\b(INC\d{4,})\b", text, re.IGNORECASE)
    if m_sn:
        return m_sn.group(1).upper()
    for m_key in re.finditer(r"\b([A-Z]{2,10}-\d+)\b", text):
        candidate = m_key.group(1)
        prefix = candidate.split("-", 1)[0]
        if prefix not in {"FORTIGATE", "CHECKPOINT", "CORE", "RACK", "SFP", "RX", "TX"}:
            return candidate
    return ""


class FallbackTextAgent:
    """
    Deterministic Hinglish / Marathi / English NOC NLU router used when:
      1) Text-input fallback is invoked without a live audio stream / API key, or
      2) Running one-click scripted demo scenarios offline/online.
    Calls the exact same server-side ToolExecutor & confirmation gate.
    """

    def __init__(self, executor: ToolExecutor):
        self.executor = executor

    def process_utterance(self, user_text: str) -> Tuple[str, List[Dict[str, Any]], bool]:
        """
        Returns (reply_text, tool_events, interrupted_flag).
        """
        text = (user_text or "").strip()
        low = text.lower()
        lang = detect_language_badge(text)
        tool_events: List[Dict[str, Any]] = []
        interrupted = False

        # 1) Check pending confirmation flow first
        if self.executor.pending_action is not None:
            prio_amend = _extract_priority(text)
            is_cancel = bool(re.search(r"\b(nahi|nako|no|cancel|mat|stop|band)\b", low))
            is_pause_amend = bool(re.search(r"\b(ruko|wait|change|badal|kar de|make it)\b", low)) and prio_amend is not None
            is_confirm = bool(re.search(r"\b(haan|han|yes|confirm|ok|theek|kara|ho|karo|proceed)\b", low))

            if is_cancel and not prio_amend:
                res = self.executor.confirm_action(yes=False, transcript_snippet=text)
                tool_events.append({"name": "confirm_action", "args": {"yes": False}, "result": res})
                if lang == "मराठी":
                    return "ठीक आहे, action cancel केली आहे.", tool_events, True
                if lang == "हिंदी":
                    return "Theek hai, pending action cancel kar diya hai.", tool_events, True
                return "Understood. Cancelled the pending action.", tool_events, True

            if is_pause_amend or (prio_amend and not is_confirm):
                interrupted = True
                res = self.executor.amend_pending_action(priority=prio_amend, transcript_snippet=text)
                tool_events.append({"name": "amend_pending_action", "args": {"priority": prio_amend}, "result": res})
                pa = res.get("pending_action", {})
                if lang == "मराठी":
                    return f"समजले, priority {prio_amend} केली आहे ({pa.get('summary_text', '')}). Confirm करू का?", tool_events, interrupted
                if lang == "हिंदी":
                    return f"Ruk gaya, {prio_amend} set kar diya hai: {pa.get('summary_text', '')}. Confirm karoon?", tool_events, interrupted
                return f"Paused and updated priority to {prio_amend}: {pa.get('summary_text', '')}. Should I confirm?", tool_events, interrupted

            if is_confirm:
                res = self.executor.confirm_action(yes=True, amended_priority=prio_amend, transcript_snippet=text)
                tool_events.append({"name": "confirm_action", "args": {"yes": True}, "result": res})
                return res.get("message", "Confirmed and executed."), tool_events, False

        # 2) Handover summary
        if re.search(r"\b(handover|shift|summary)\b", low):
            tickets = self.executor.list_open_tickets(transcript_snippet=text)
            tool_events.append({"name": "list_open_tickets", "args": {}, "result": tickets})
            staged = self.executor.generate_handover_summary(transcript_snippet=text)
            tool_events.append({"name": "generate_handover_summary", "args": {}, "result": staged})
            count = len(tickets.get("tickets", []))
            if lang == "मराठी":
                return f"सध्या {count} open tickets आहेत. Shift handover summary तयार करून log करू का? हो किंवा नाही सांगा.", tool_events, False
            if lang == "हिंदी":
                return f"Abhi {count} open tickets hain. Shift handover summary generate karke log karoon? Confirm boliye.", tool_events, False
            return f"There are {count} open tickets. Ready to generate and log shift handover summary — confirm?", tool_events, False

        # 3) Incident log note
        if re.search(r"\b(note|log|update|daal|likh|add)\b", low) and (_extract_ticket_id(text) or "ticket" in low or "incident" in low):
            tid = _extract_ticket_id(text)
            if not tid:
                open_t = self.executor.list_open_tickets(transcript_snippet=text)
                tool_events.append({"name": "list_open_tickets", "args": {}, "result": open_t})
                tid = open_t["tickets"][0]["id"] if open_t["tickets"] else "INC-101"
            note = re.sub(r"^(add|log|update|note)\s*", "", text, flags=re.IGNORECASE).strip() or text
            staged = self.executor.update_incident_log(tid, note, transcript_snippet=text)
            tool_events.append({"name": "update_incident_log", "args": {"ticket_id": tid, "note": note}, "result": staged})
            if lang == "मराठी":
                return f"{tid} मध्ये incident note add करण्यासाठी तयार आहे. Confirm करू का?", tool_events, False
            if lang == "हिंदी":
                return f"{tid} ke incident log mein note add karoon? Confirm boliye.", tool_events, False
            return f"Staged incident log note for {tid}. Confirm to save?", tool_events, False

        # 4) Set priority on existing ticket
        if re.search(r"\b(priority|p1|p2|p3|p4)\b", low) and _extract_ticket_id(text):
            tid = _extract_ticket_id(text)
            prio = _extract_priority(text) or "P1"
            staged = self.executor.set_priority(tid, prio, transcript_snippet=text)
            tool_events.append({"name": "set_priority", "args": {"ticket_id": tid, "priority": prio}, "result": staged})
            return f"Staged priority update on {tid} to {prio}. Confirm to execute?", tool_events, False

        # 5) Create ticket
        if re.search(r"\b(ticket|create|banao|raise|open|banav|khol)\b", low):
            device = _extract_device(text) or "Fortigate-01"
            prio = _extract_priority(text) or "P2"
            alerts = self.executor.get_recent_alerts(device, transcript_snippet=text)
            tool_events.append({"name": "get_recent_alerts", "args": {"device": device}, "result": alerts})
            top_msg = alerts["alerts"][0]["message"] if alerts["alerts"] else f"Fault reported on {device}"
            summary = f"{device} alert: {top_msg[:95]}"
            staged = self.executor.create_ticket(device, summary, prio, transcript_snippet=text)
            tool_events.append({"name": "create_ticket", "args": {"device": device, "priority": prio, "summary": summary}, "result": staged})
            if lang == "मराठी":
                return f"{device} साठी {prio} ticket तयार करू का? Confirm किंवा cancel सांगा.", tool_events, False
            if lang == "हिंदी":
                return f"{device} par {prio} ticket stage kiya hai. Confirm karoon ya priority change karni hai?", tool_events, False
            return f"Staged {prio} ticket for {device}. Say confirm to create, or cancel/amend priority.", tool_events, False

        # 6) Read alerts
        if re.search(r"\b(alert|alerts|alarm|kya hua|kay jhala|warning)\b", low):
            device = _extract_device(text)
            res = self.executor.get_recent_alerts(device, transcript_snippet=text)
            tool_events.append({"name": "get_recent_alerts", "args": {"device": device}, "result": res})
            alerts = res.get("alerts", [])
            if not alerts:
                return f"No active alerts on {device or 'any device'}.", tool_events, False
            top = alerts[0]
            if lang == "मराठी":
                return f"{top['device']} {top['interface']} वर {top['severity']} alert आहे: {top['code']}. {top['message']}", tool_events, False
            if lang == "हिंदी":
                return f"{top['device']} {top['interface']} par {top['severity']} alert hai ({top['code']}): {top['message']}", tool_events, False
            return f"{top['device']} {top['interface']} has a {top['severity']} {top['code']} alert: {top['message']}", tool_events, False

        # 7) Read open tickets
        if re.search(r"\b(tickets|open|list)\b", low) and not re.search(r"\b(crc|drops|sfp|duplex|interface)\b", low):
            res = self.executor.list_open_tickets(transcript_snippet=text)
            tool_events.append({"name": "list_open_tickets", "args": {}, "result": res})
            tickets = res.get("tickets", [])
            items = ", ".join(f"{t['id']} ({t['priority']} {t['device']})" for t in tickets[:4])
            return f"{len(tickets)} open tickets: {items}.", tool_events, False

        # 8) Interface / CRC / SFP check
        device = _extract_device(text) or "Fortigate-01"
        iface = _extract_interface(text)
        res = self.executor.get_interface_status(device, iface, transcript_snippet=text)
        tool_events.append({"name": "get_interface_status", "args": {"device": device, "interface": iface}, "result": res})
        if not res.get("ok"):
            return res.get("error", "Device/interface not found."), tool_events, False
        ifaces = res["interfaces"]
        # Pick highest error interface if user asked generally
        focus = max(ifaces, key=lambda x: x["crc_errors"] + x["packet_drops"])
        if lang == "मराठी":
            return (
                f"{focus['device']} {focus['name']} {focus['link_state']} आहे: "
                f"CRC errors {focus['crc_errors']}, drops {focus['packet_drops']}, "
                f"duplex {focus['duplex']}, SFP {focus['sfp_flag']} ({focus['rx_dbm']} dBm)."
            ), tool_events, False
        if lang == "हिंदी":
            return (
                f"{focus['device']} {focus['name']} par {focus['crc_errors']} CRC errors aur {focus['packet_drops']} packet drops hain. "
                f"Duplex {focus['duplex']} aur SFP {focus['sfp_flag']} ({focus['rx_dbm']} dBm) hai."
            ), tool_events, False
        return (
            f"{focus['device']} {focus['name']} is {focus['link_state']}: "
            f"{focus['crc_errors']} CRC errors, {focus['packet_drops']} drops, "
            f"duplex {focus['duplex']}, SFP {focus['sfp_flag']} ({focus['rx_dbm']} dBm)."
        ), tool_events, False
