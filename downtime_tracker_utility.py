import urllib.request
import json
import re
import uuid
import sys
import os
import argparse
import threading
from datetime import datetime, timezone, timedelta

# GUI Imports
try:
    import tkinter as tk
    from tkinter import ttk, scrolledtext, messagebox
    GUI_AVAILABLE = True
except ImportError:
    GUI_AVAILABLE = False

def load_config():
    config = {
        "CONFLUENCE_TOKEN": "",
        "JIRA_TOKEN": "",
        "PAGE_ID": "",
        "CONFLUENCE_URL": "https://confluence.wsgc.com",
        "JIRA_URL": "https://jira.wsgc.com"
    }
    # Look for config.txt next to script/exe
    base_dir = os.path.dirname(os.path.abspath(sys.argv[0]))
    config_path = os.path.join(base_dir, "config.txt")
    if not os.path.exists(config_path):
        config_path = os.path.join(os.getcwd(), "config.txt")
        
    if os.path.exists(config_path):
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith('#'):
                        continue
                    if '=' in line:
                        parts = line.split('=', 1)
                        key = parts[0].strip()
                        val = parts[1].strip()
                        if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
                            val = val[1:-1]
                        config[key] = val
        except Exception as e:
            print(f"Error loading config.txt: {e}")
    return config

CONFIG = load_config()

CONFLUENCE_TOKEN = CONFIG.get("CONFLUENCE_TOKEN", "")
JIRA_TOKEN = CONFIG.get("JIRA_TOKEN", "")
PAGE_ID = CONFIG.get("PAGE_ID", "")
CONFLUENCE_URL = CONFIG.get("CONFLUENCE_URL", "https://confluence.wsgc.com")
JIRA_URL = CONFIG.get("JIRA_URL", "https://jira.wsgc.com")

base_dir = os.path.dirname(os.path.abspath(sys.argv[0]))
CACHE_FILE = os.path.join(base_dir, "jira_cache.json")

IST = timezone(timedelta(hours=5, minutes=30))

# ----------------- Helper Logic -----------------
def load_cache():
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_cache(cache):
    try:
        with open(CACHE_FILE, 'w', encoding='utf-8') as f:
            json.dump(cache, f, indent=2)
    except Exception as e:
        print(f"Error saving cache: {e}")

def parse_iso_datetime(dt_str):
    if dt_str.endswith("00") and len(dt_str) > 5 and dt_str[-5] in ('+', '-'):
        dt_str = dt_str[:-2] + ":" + dt_str[-2:]
    try:
        dt = datetime.fromisoformat(dt_str)
    except Exception:
        cleaned = re.sub(r'\.\d+', '', dt_str).replace(":", "")
        dt = datetime.strptime(cleaned[:19], "%Y-%m-%dT%H:%M:%S")
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(IST)

def format_downtime(created_str, resolved_str):
    if not resolved_str:
        return ""
    dt_created = parse_iso_datetime(created_str)
    dt_resolved = parse_iso_datetime(resolved_str)
    diff = dt_resolved - dt_created
    total_seconds = diff.total_seconds()
    if total_seconds < 0:
        return "0 minutes"
    hours = total_seconds / 3600.0
    if hours < 1.0:
        minutes = round(total_seconds / 60.0)
        return f"{minutes} minutes"
    else:
        hours_rounded = round(hours, 2)
        if hours_rounded == 1.0:
            return "1 hour"
        elif hours_rounded.is_integer():
            return f"{int(hours_rounded)} hours"
        else:
            return f"{hours_rounded} hours"

def get_system_column_index(key):
    k = key.upper()
    if k.startswith("WMOS"):
        return 1
    elif k.startswith("SCNS"):
        return 2
    elif k.startswith("RMS"):
        return 3
    elif k.startswith("TIBCO") or k.startswith("TIB"):
        return 4
    elif k.startswith("STER") or k.startswith("STERLING"):
        return 5
    elif k.startswith("MS") or k.startswith("MICRO") or k.startswith("CMOOB"):
        return 6
    elif k.startswith("KIBANA"):
        return 7
    elif k.startswith("PRO") or k.startswith("PROSHIP"):
        return 8
    return 1

def make_jira_macro(issue_key):
    macro_uuid = str(uuid.uuid4())
    return (
        f'<ac:structured-macro ac:name="jira" ac:schema-version="1" ac:macro-id="{macro_uuid}">'
        f'<ac:parameter ac:name="server">JIRA</ac:parameter>'
        f'<ac:parameter ac:name="serverId">7891ee21-74af-3ed1-ad3d-5ce881def700</ac:parameter>'
        f'<ac:parameter ac:name="key">{issue_key}</ac:parameter>'
        f'</ac:structured-macro>'
    )

def parse_date(date_str):
    clean_date = re.sub(r'<[^>]+>', '', date_str).strip()
    clean_date = clean_date.replace('\xa0', ' ')
    if not clean_date:
        return datetime.min

    formats = [
        "%d/%b/%y",     # 09/Jun/26
        "%d/%m/%y",     # 25/11/25
        "%d/%m/%Y",     # 14/11/2025
        "%d-%b-%y",     # 13-Oct-25
        "%d/%b/%Y",     # 09/Jun/2026
        "%Y-%m-%d",     # 2026-06-09
    ]

    for fmt in formats:
        try:
            return datetime.strptime(clean_date.strip(), fmt)
        except ValueError:
            continue
    return datetime.min

def open_confluence_page(log_func=print):
    url = f"{CONFLUENCE_URL}/pages/viewpage.action?pageId={PAGE_ID}"
    log_func(f"Opening Confluence Downtime Tracker page in browser: {url}")
    import webbrowser
    webbrowser.open(url)

# ----------------- Confluence / Jira Engine -----------------
def fetch_confluence_page(log_func=print):
    url = f"{CONFLUENCE_URL}/rest/api/content/{PAGE_ID}?expand=body.storage,version"
    req = urllib.request.Request(url)
    req.add_header('Authorization', f'Bearer {CONFLUENCE_TOKEN}')
    req.add_header('Accept', 'application/json')
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read().decode('utf-8'))

def update_confluence_page(new_body, current_version, title, space_key, log_func=print):
    url = f"{CONFLUENCE_URL}/rest/api/content/{PAGE_ID}?minorEdit=true"
    payload = {
        "id": PAGE_ID,
        "type": "page",
        "title": title,
        "space": {"key": space_key},
        "body": {
            "storage": {
                "value": new_body,
                "representation": "storage"
            }
        },
        "version": {
            "number": current_version + 1
        }
    }
    req = urllib.request.Request(url, method='PUT')
    req.add_header('Authorization', f'Bearer {CONFLUENCE_TOKEN}')
    req.add_header('Content-Type', 'application/json')
    req.add_header('Accept', 'application/json')
    data = json.dumps(payload).encode('utf-8')
    with urllib.request.urlopen(req, data=data) as r:
        return json.loads(r.read().decode('utf-8'))

def fetch_jira_issue(key, log_func=print):
    url = f"{JIRA_URL}/rest/api/2/issue/{key}"
    req = urllib.request.Request(url)
    req.add_header('Authorization', f'Bearer {JIRA_TOKEN}')
    req.add_header('Accept', 'application/json')
    try:
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read().decode('utf-8'))
    except Exception as e:
        log_func(f"Error fetching Jira ticket {key}: {e}")
        return None

def add_jiras(jira_keys, is_showstopper=True, log_func=print):
    log_func(f"Adding new Jira tickets (Showstopper: {is_showstopper}): {jira_keys}")
    
    log_func("Fetching Confluence Downtime Tracker page to check existing Jiras...")
    page_data = fetch_confluence_page(log_func)
    html_content = page_data.get('body', {}).get('storage', {}).get('value', '')
    title = page_data.get('title')
    space_key = page_data.get('space', {}).get('key', 'SCES')
    current_version = page_data.get('version', {}).get('number')
    
    tr_pat = re.compile(r'(<tr[^>]*>)(.*?)(</tr>)', re.DOTALL)
    td_pat = re.compile(r'(<t[dh][^>]*>)(.*?)(</t[dh]>)', re.DOTALL)
    
    rows = list(tr_pat.finditer(html_content))
    if not rows:
        log_func("Error: Could not find any rows in the page table.")
        return
        
    header_row = rows[0].group(0)
    data_rows = rows[1:]
    
    all_rows = []
    keys_already_present = set()
    
    for match in data_rows:
        tr_html = match.group(0)
        tr_content = match.group(2)
        cells = list(td_pat.finditer(tr_content))
        
        keys_in_row = re.findall(r'key">([^<]+)</ac:parameter>', tr_html)
        keys_in_row = [k.strip() for k in keys_in_row]
        for key in keys_in_row:
            keys_already_present.add(key)
            
        date_text = cells[0].group(2) if cells else ""
        dt = parse_date(date_text)
        all_rows.append((dt, tr_html))

    # Filter keys before calling Jira API
    new_keys_to_fetch = []
    for key in jira_keys:
        key = key.strip()
        if not key:
            continue
        if key in keys_already_present:
            log_func(f"Jira {key} is already present in the table. Skipping.")
            continue
        new_keys_to_fetch.append(key)
        
    if not new_keys_to_fetch:
        log_func("No new Jiras to add (all supplied keys are already present).")
        return

    # Fetch details for new keys
    new_rows = []
    for key in new_keys_to_fetch:
        issue = fetch_jira_issue(key, log_func)
        if not issue:
            log_func(f"Skipping {key} as details could not be retrieved.")
            continue
        fields = issue.get('fields', {})
        created = fields.get('created')
        resolved = fields.get('resolutiondate') or fields.get('updated')
        status = fields.get('status', {}).get('name', '')
        
        dt_created = parse_iso_datetime(created)
        months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        date_formatted = f"{dt_created.day:02d}/{months[dt_created.month - 1]}/{str(dt_created.year)[-2:]}"
        
        downtime_str = ""
        if status.lower() in ["closed", "resolved", "done"]:
            downtime_str = format_downtime(created, resolved)
            
        col_idx = get_system_column_index(key)
        row_cells = [""] * 11
        row_cells[0] = f'<th style="text-align: center;"><div class="content-wrapper"><p>{date_formatted}</p></div></th>'
        
        for idx in range(1, 9):
            if idx == col_idx:
                row_cells[idx] = f'<td><div class="content-wrapper"><p>{make_jira_macro(key)}</p></div></td>'
            else:
                row_cells[idx] = '<td><br /></td>'
                
        downtime_cell_val = f"<p>{downtime_str}</p>" if downtime_str else "<br />"
        row_cells[9] = f'<td>{downtime_cell_val}</td>'
        
        comment_val = "[Showstopper]" if is_showstopper else "[Partial Downtime] few services down"
        comment_cell_val = f"<p>{comment_val}</p>" if comment_val else "<br />"
        row_cells[10] = f'<td><div class="content-wrapper">{comment_cell_val}</div></td>'
        
        row_html = "<tr>" + "".join(row_cells) + "</tr>"
        new_rows.append((dt_created.replace(tzinfo=None), row_html, key))
        log_func(f"Added {key} with date {dt_created} to the tracker list.")

    if not new_rows:
        log_func("No new valid rows fetched to insert.")
        return

    for dt_created, row_html, key in new_rows:
        all_rows.append((dt_created, row_html))
        
    all_rows.sort(key=lambda x: x[0], reverse=True)
    sorted_tr_list = [header_row] + [row[1] for row in all_rows]
    
    table_start_pat = re.compile(r'<table[^>]*>\s*<tbody>', re.DOTALL)
    table_end_pat = re.compile(r'</tbody>\s*</table>', re.DOTALL)
    
    m_start = table_start_pat.search(html_content)
    m_end = table_end_pat.search(html_content)
    
    if m_start and m_end:
        updated_table_body = "\n" + "\n".join(sorted_tr_list) + "\n"
        updated_html = html_content[:m_start.end()] + updated_table_body + html_content[m_end.start():]
        
        log_func("Updating Confluence tracker...")
        res = update_confluence_page(updated_html, current_version, title, space_key, log_func)
        log_func(f"Updated page successfully! New version: {res.get('version', {}).get('number')}")
    else:
        log_func("Table structure not matched.")

def remove_jiras(jira_keys, log_func=print):
    log_func(f"Removing Jira tickets: {jira_keys}")
    
    log_func("Fetching Confluence Downtime Tracker page...")
    page_data = fetch_confluence_page(log_func)
    html_content = page_data.get('body', {}).get('storage', {}).get('value', '')
    title = page_data.get('title')
    space_key = page_data.get('space', {}).get('key', 'SCES')
    current_version = page_data.get('version', {}).get('number')
    
    tr_pat = re.compile(r'(<tr[^>]*>)(.*?)(</tr>)', re.DOTALL)
    
    rows = list(tr_pat.finditer(html_content))
    if not rows:
        log_func("Error: Could not find any rows in the page table.")
        return
        
    header_row = rows[0].group(0)
    data_rows = rows[1:]
    
    keys_to_remove = {k.strip().upper() for k in jira_keys if k.strip()}
    
    remaining_rows = []
    removed_keys = []
    
    for match in data_rows:
        tr_html = match.group(0)
        
        keys_in_row = re.findall(r'key">([^<]+)</ac:parameter>', tr_html)
        keys_in_row = [k.strip().upper() for k in keys_in_row]
        
        matched = False
        for k in keys_in_row:
            if k in keys_to_remove:
                matched = True
                removed_keys.append(k)
        
        if not matched:
            remaining_rows.append(tr_html)
            
    if not removed_keys:
        log_func("No matching Jiras found to remove.")
        return
        
    # Reconstruct the table
    sorted_tr_list = [header_row] + remaining_rows
    
    table_start_pat = re.compile(r'<table[^>]*>\s*<tbody>', re.DOTALL)
    table_end_pat = re.compile(r'</tbody>\s*</table>', re.DOTALL)
    
    m_start = table_start_pat.search(html_content)
    m_end = table_end_pat.search(html_content)
    
    if m_start and m_end:
        updated_table_body = "\n" + "\n".join(sorted_tr_list) + "\n"
        updated_html = html_content[:m_start.end()] + updated_table_body + html_content[m_end.start():]
        
        log_func(f"Updating Confluence tracker (removing {', '.join(removed_keys)})...")
        res = update_confluence_page(updated_html, current_version, title, space_key, log_func)
        log_func(f"Updated page successfully! New version: {res.get('version', {}).get('number')}")
        
        # Clean from cache
        cache = load_cache()
        changed = False
        for rk in removed_keys:
            for cache_key in list(cache.keys()):
                if cache_key.upper() == rk:
                    del cache[cache_key]
                    changed = True
        if changed:
            save_cache(cache)
    else:
        log_func("Table structure not matched.")

def sync_jiras(log_func=print):
    log_func("Syncing open Jira tickets on the Downtime Tracker...")
    
    page_data = fetch_confluence_page(log_func)
    html_content = page_data.get('body', {}).get('storage', {}).get('value', '')
    title = page_data.get('title')
    space_key = page_data.get('space', {}).get('key', 'SCES')
    current_version = page_data.get('version', {}).get('number')
    
    tr_pat = re.compile(r'(<tr[^>]*>)(.*?)(</tr>)', re.DOTALL)
    td_pat = re.compile(r'(<t[dh][^>]*>)(.*?)(</t[dh]>)', re.DOTALL)
    
    rows = list(tr_pat.finditer(html_content))
    if not rows:
        log_func("No rows found in the Confluence page.")
        return
        
    header_row = rows[0].group(0)
    data_rows = rows[1:]
    
    updated_rows = []
    changes_made = False
    
    for match in data_rows:
        tr_html = match.group(0)
        tr_content = match.group(2)
        cells = list(td_pat.finditer(tr_content))
        
        if len(cells) < 10:
            updated_rows.append(tr_html)
            continue
            
        downtime_cell_content = cells[9].group(2)
        clean_downtime = re.sub(r'<[^>]+>', '', downtime_cell_content).strip()
        clean_downtime = clean_downtime.replace('\xa0', ' ')
        
        is_empty_or_in_progress = not clean_downtime or clean_downtime.lower() in ["in progress", "tbd", "tbc", "blank"]
        
        if is_empty_or_in_progress:
            keys_in_row = re.findall(r'key">([^<]+)</ac:parameter>', tr_html)
            keys_in_row = [k.strip() for k in keys_in_row]
            
            if keys_in_row:
                target_key = keys_in_row[0]
                log_func(f"Checking Jira {target_key} to see if it is closed...")
                issue = fetch_jira_issue(target_key, log_func)
                if issue:
                    fields = issue.get('fields', {})
                    status = fields.get('status', {}).get('name', '')
                    if status.lower() in ["closed", "resolved", "done"]:
                        created = fields.get('created')
                        resolved = fields.get('resolutiondate') or fields.get('updated')
                        downtime_str = format_downtime(created, resolved)
                        
                        if downtime_str:
                            new_cells = []
                            for c_idx, cell_match in enumerate(cells):
                                if c_idx == 9:
                                    new_cells.append(f'<td><p>{downtime_str}</p></td>')
                                else:
                                    new_cells.append(cell_match.group(0))
                            tr_html = match.group(1) + "".join(new_cells) + match.group(3)
                            changes_made = True
                            log_func(f"Sync complete for {target_key}: resolved to {downtime_str} downtime.")
        
        updated_rows.append(tr_html)
        
    if not changes_made:
        log_func("No open tickets resolved or no changes needed to sync.")
        return
        
    table_start_pat = re.compile(r'<table[^>]*>\s*<tbody>', re.DOTALL)
    table_end_pat = re.compile(r'</tbody>\s*</table>', re.DOTALL)
    
    m_start = table_start_pat.search(html_content)
    m_end = table_end_pat.search(html_content)
    
    if m_start and m_end:
        updated_table_body = "\n" + "\n".join([header_row] + updated_rows) + "\n"
        updated_html = html_content[:m_start.end()] + updated_table_body + html_content[m_end.start():]
        
        log_func("Updating Confluence page with synced downtime hours...")
        res = update_confluence_page(updated_html, current_version, title, space_key, log_func)
        log_func(f"Page synced successfully! New version: {res.get('version', {}).get('number')}")
    else:
        log_func("Table format mismatch.")

# ----------------- Dashboard Processing Logic -----------------
def get_downtime_intervals(log_func=print):
    page_data = fetch_confluence_page(log_func)
    html_content = page_data.get('body', {}).get('storage', {}).get('value', '')
    
    tr_pat = re.compile(r'(<tr[^>]*>)(.*?)(</tr>)', re.DOTALL)
    td_pat = re.compile(r'(<t[dh][^>]*>)(.*?)(</t[dh]>)', re.DOTALL)
    
    rows = list(tr_pat.finditer(html_content))
    if not rows:
        return []
        
    data_rows = rows[1:]
    
    key_to_comment = {}
    keys = []
    
    for match in data_rows:
        tr_html = match.group(0)
        tr_content = match.group(2)
        cells = list(td_pat.finditer(tr_content))
        
        row_keys = re.findall(r'key">([^<]+)</ac:parameter>', tr_html)
        row_keys = [k.strip() for k in row_keys if k.strip()]
        
        comment_text = ""
        if len(cells) >= 11:
            comment_cell_content = cells[10].group(2)
            comment_text = re.sub(r'<[^>]+>', '', comment_cell_content).strip()
            comment_text = comment_text.replace('\xa0', ' ')
            
        for rk in row_keys:
            key_to_comment[rk] = comment_text
            keys.append(rk)
            
    keys = sorted(list(set(keys)))
    cache = load_cache()
    updated_cache = {}
    intervals = []

    log_func(f"Scanning tracker Jiras for stats...")
    for key in keys:
        cached_data = cache.get(key)
        if cached_data and cached_data.get('status', '').lower() in ["closed", "resolved", "done"]:
            updated_cache[key] = cached_data
        else:
            jira_data = fetch_jira_issue(key, log_func)
            if jira_data:
                fields = jira_data.get('fields', {})
                created = fields.get('created')
                resolved = fields.get('resolutiondate') or fields.get('updated')
                status = fields.get('status', {}).get('name', 'Unknown')
                summary = fields.get('summary', '')
                updated_cache[key] = {
                    "created": created,
                    "resolved": resolved,
                    "status": status,
                    "summary": summary
                }
            else:
                if cached_data:
                    updated_cache[key] = cached_data

    save_cache(updated_cache)
    now_ist = datetime.now(IST)

    for key, data in updated_cache.items():
        start_dt = parse_iso_datetime(data["created"])
        end_dt = parse_iso_datetime(data["resolved"]) if data.get("resolved") else now_ist
        status = data.get("status", "").lower()

        if status not in ["closed", "resolved", "done"]:
            end_dt = now_ist

        comment = key_to_comment.get(key, "")
        summary_lower = data.get("summary", "").lower()
        comment_lower = comment.lower()

        is_showstopper = False
        if "lgx kafka" in summary_lower or "logistics kafka" in summary_lower:
            is_showstopper = True
        elif "showstopper" in comment_lower:
            is_showstopper = True

        intervals.append({
            "key": key,
            "summary": data.get("summary", ""),
            "start": start_dt,
            "end": end_dt,
            "status": status,
            "is_showstopper": is_showstopper,
            "comment": comment
        })

    return intervals

def merge_intervals(ivs):
    if not ivs:
        return []
    sorted_ivs = sorted(ivs, key=lambda x: x["start"])
    merged = []
    curr = {
        "start": sorted_ivs[0]["start"],
        "end": sorted_ivs[0]["end"],
        "keys": [sorted_ivs[0]["key"]],
        "details": [{
            "key": sorted_ivs[0]["key"],
            "summary": sorted_ivs[0]["summary"],
            "start_time": sorted_ivs[0]["start"].strftime("%I:%M %p"),
            "end_time": sorted_ivs[0]["end"].strftime("%I:%M %p")
        }]
    }
    for iv in sorted_ivs[1:]:
        if iv["start"] <= curr["end"]:
            curr["end"] = max(curr["end"], iv["end"])
            curr["keys"].append(iv["key"])
            curr["details"].append({
                "key": iv["key"],
                "summary": iv["summary"],
                "start_time": iv["start"].strftime("%I:%M %p"),
                "end_time": iv["end"].strftime("%I:%M %p")
            })
        else:
            merged.append(curr)
            curr = {
                "start": iv["start"],
                "end": iv["end"],
                "keys": [iv["key"]],
                "details": [{
                    "key": iv["key"],
                    "summary": iv["summary"],
                    "start_time": iv["start"].strftime("%I:%M %p"),
                    "end_time": iv["end"].strftime("%I:%M %p")
                }]
            }
    merged.append(curr)
    return merged

def calculate_dashboard_data(log_func=print):
    intervals = get_downtime_intervals(log_func)
    now_ist = datetime.now(IST)
    
    days_data = []
    
    for i in range(7):
        day_date = (now_ist - timedelta(days=i)).date()
        day_start = datetime(day_date.year, day_date.month, day_date.day, 0, 0, 0, tzinfo=IST)
        day_end = datetime(day_date.year, day_date.month, day_date.day, 23, 59, 59, 999999, tzinfo=IST)
        
        # Collect intervals overlapping this day
        day_showstopper_ivs = []
        day_partial_ivs = []
        
        for iv in intervals:
            overlap_start = max(iv["start"], day_start)
            overlap_end = min(iv["end"], day_end)
            
            if overlap_start < overlap_end:
                item = {
                    "key": iv["key"],
                    "summary": iv["summary"],
                    "start": overlap_start,
                    "end": overlap_end
                }
                if iv["is_showstopper"]:
                    day_showstopper_ivs.append(item)
                else:
                    day_partial_ivs.append(item)
        
        # Merge separately
        merged_showstoppers = merge_intervals(day_showstopper_ivs)
        merged_partials = merge_intervals(day_partial_ivs)
        
        # Calculate effective showstopper duration for uptime/downtime stats
        effective_showstopper_seconds = 0
        timeline_showstoppers = []
        for iv in merged_showstoppers:
            duration = (iv["end"] - iv["start"]).total_seconds()
            effective_showstopper_seconds += duration
            
            start_pct = ((iv["start"] - day_start).total_seconds() / 86400.0)
            end_pct = ((iv["end"] - day_start).total_seconds() / 86400.0)
            timeline_showstoppers.append({
                "keys": sorted(list(set(iv["keys"]))),
                "details": iv["details"],
                "start_pct": start_pct,
                "end_pct": end_pct
            })

        # Process partials
        timeline_partials = []
        for iv in merged_partials:
            start_pct = ((iv["start"] - day_start).total_seconds() / 86400.0)
            end_pct = ((iv["end"] - day_start).total_seconds() / 86400.0)
            timeline_partials.append({
                "keys": sorted(list(set(iv["keys"]))),
                "details": iv["details"],
                "start_pct": start_pct,
                "end_pct": end_pct
            })

        effective_hours = effective_showstopper_seconds / 3600.0
        uptime_hours = max(24.0 - effective_hours, 0.0)

        days_data.append({
            "date": day_date.strftime("%d/%m"),
            "day_name": day_date.strftime("%a"),
            "effective_downtime_hours": round(effective_hours, 2),
            "effective_downtime_text": f"{int(effective_showstopper_seconds // 3600)}h {int((effective_showstopper_seconds % 3600) // 60)}m",
            "uptime_hours": round(uptime_hours, 2),
            "uptime_text": f"{int((86400 - effective_showstopper_seconds) // 3600)}h {int(((86400 - effective_showstopper_seconds) % 3600) // 60)}m",
            "timeline_showstopper": timeline_showstoppers,
            "timeline_partial": timeline_partials
        })

    # Find open Jiras detail
    open_jiras_list = []
    for iv in intervals:
        if iv["status"] not in ["closed", "resolved", "done"]:
            duration_delta = now_ist - iv["start"]
            duration_str = f"{int(duration_delta.total_seconds() // 3600)}h {int((duration_delta.total_seconds() % 3600) // 60)}m"
            open_jiras_list.append({
                "key": iv["key"],
                "summary": iv["summary"],
                "duration": duration_str,
                "type": "Showstopper" if iv["is_showstopper"] else "Partial Outage"
            })

    weekly_downtime_sec = sum([d["effective_downtime_hours"] * 3600 for d in days_data])
    weekly_uptime_sec = max((7 * 86400) - weekly_downtime_sec, 0)
    
    weekly_summary = {
        "weekly_downtime_text": f"{int(weekly_downtime_sec // 3600)}h {int((weekly_downtime_sec % 3600) // 60)}m",
        "weekly_uptime_text": f"{int(weekly_uptime_sec // 3600)}h {int((weekly_uptime_sec % 3600) // 60)}m",
        "total_jiras": len(intervals),
        "open_jiras_count": len(open_jiras_list),
        "open_jiras_list": open_jiras_list
    }

    return {
        "weekly": weekly_summary,
        "days": days_data
    }

# ----------------- Tkinter GUI Application -----------------
class DowntimeTrackerUI:
    def __init__(self, root):
        self.root = root
        self.root.title("TimeFlow - System Downtime Tracker")
        self.root.geometry("1100x650")
        self.root.configure(bg="#18181b")
        
        # Configure Styles
        self.style = ttk.Style()
        self.style.theme_use("clam")
        self.style.configure(".", background="#18181b", foreground="#f4f4f5", font=("Segoe UI", 10))
        self.style.configure("TLabel", background="#18181b", foreground="#f4f4f5")
        self.style.configure("TFrame", background="#18181b")
        
        self.style.configure("Action.TButton", background="#3f3f46", foreground="#f4f4f5", borderwidth=0, font=("Segoe UI", 10, "bold"))
        self.style.map("Action.TButton", background=[("active", "#52525b")])
        self.style.configure("Sync.TButton", background="#0f766e", foreground="#f4f4f5", borderwidth=0, font=("Segoe UI", 10, "bold"))
        self.style.map("Sync.TButton", background=[("active", "#115e59")])
        self.style.configure("Open.TButton", background="#27272a", foreground="#f4f4f5", borderwidth=0, font=("Segoe UI", 10, "bold"))
        self.style.map("Open.TButton", background=[("active", "#3f3f46")])
        self.style.configure("Remove.TButton", background="#9f1239", foreground="#f4f4f5", borderwidth=0, font=("Segoe UI", 10, "bold"))
        self.style.map("Remove.TButton", background=[("active", "#881337")])
        
        self.open_jiras_data = []
        self.create_layout()
        self.trigger_refresh()
 
    def create_layout(self):
        title_lbl = ttk.Label(self.root, text="TimeFlow System Downtime Dashboard", font=("Segoe UI", 18, "bold"), foreground="#0d9488")
        title_lbl.pack(pady=15, padx=20, anchor=tk.W)
 
        main_pane = ttk.Frame(self.root)
        main_pane.pack(fill=tk.BOTH, expand=True, padx=20, pady=10)
 
        # Left Panel: Visual Analytics
        left_panel = ttk.LabelFrame(main_pane, text=" System Analytics & Timelines (Click timeline block for info) ", padding=15)
        left_panel.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 10))
 
        metrics_frame = ttk.Frame(left_panel)
        metrics_frame.pack(fill=tk.X, pady=(0, 20))
 
        self.uptime_val = tk.StringVar(value="0h 0m")
        self.downtime_val = tk.StringVar(value="0h 0m")
        self.open_val = tk.StringVar(value="0")
        
        # Cards Layout
        card_uptime = tk.Frame(metrics_frame, bg="#27272a", bd=1, relief=tk.SOLID, padx=15, pady=10)
        card_uptime.grid(row=0, column=0, padx=10, sticky="nsew")
        tk.Frame(card_uptime, bg="#0d9488", height=4).pack(fill=tk.X, side=tk.TOP, pady=(0, 5))
        tk.Label(card_uptime, text="Weekly Uptime", bg="#27272a", fg="#a1a1aa", font=("Segoe UI", 9, "bold")).pack()
        tk.Label(card_uptime, textvariable=self.uptime_val, bg="#27272a", fg="#f4f4f5", font=("Segoe UI", 16, "bold")).pack()
 
        card_downtime = tk.Frame(metrics_frame, bg="#27272a", bd=1, relief=tk.SOLID, padx=15, pady=10)
        card_downtime.grid(row=0, column=1, padx=10, sticky="nsew")
        tk.Frame(card_downtime, bg="#be123c", height=4).pack(fill=tk.X, side=tk.TOP, pady=(0, 5))
        tk.Label(card_downtime, text="Weekly Overall Downtime", bg="#27272a", fg="#a1a1aa", font=("Segoe UI", 9, "bold")).pack()
        tk.Label(card_downtime, textvariable=self.downtime_val, bg="#27272a", fg="#f4f4f5", font=("Segoe UI", 16, "bold")).pack()
 
        # Open Jiras Card (Clickable)
        card_open = tk.Frame(metrics_frame, bg="#27272a", bd=1, relief=tk.SOLID, padx=15, pady=10, cursor="hand2")
        card_open.grid(row=0, column=2, padx=10, sticky="nsew")
        tk.Frame(card_open, bg="#b45309", height=4).pack(fill=tk.X, side=tk.TOP, pady=(0, 5))
        lbl_open = tk.Label(card_open, text="Open Jiras (Click to view)", bg="#27272a", fg="#b45309", font=("Segoe UI", 9, "bold"))
        lbl_open.pack()
        val_open = tk.Label(card_open, textvariable=self.open_val, bg="#27272a", fg="#f4f4f5", font=("Segoe UI", 16, "bold"))
        val_open.pack()
 
        # Bind click events
        card_open.bind("<Button-1>", lambda e: self.show_open_jiras())
        lbl_open.bind("<Button-1>", lambda e: self.show_open_jiras())
        val_open.bind("<Button-1>", lambda e: self.show_open_jiras())
 
        metrics_frame.columnconfigure(0, weight=1)
        metrics_frame.columnconfigure(1, weight=1)
        metrics_frame.columnconfigure(2, weight=1)
 
        # Legend header
        legend_frame = tk.Frame(left_panel, bg="#18181b")
        legend_frame.pack(fill=tk.X, pady=(10, 5))
        
        ttk.Label(legend_frame, text="Daily Timelines: ", font=("Segoe UI", 11, "bold")).pack(side=tk.LEFT)
        
        # Red Legend
        tk.Frame(legend_frame, bg="#be123c", width=12, height=12).pack(side=tk.LEFT, padx=(10, 3))
        tk.Label(legend_frame, text="Showstopper", bg="#18181b", fg="#a1a1aa", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
        
        # Orange Legend
        tk.Frame(legend_frame, bg="#b45309", width=12, height=12).pack(side=tk.LEFT, padx=(15, 3))
        tk.Label(legend_frame, text="Partial Downtime", bg="#18181b", fg="#a1a1aa", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
        
        self.timeline_container = ttk.Frame(left_panel)
        self.timeline_container.pack(fill=tk.BOTH, expand=True)
 
        # Right Panel: Controls & Log
        right_panel = ttk.LabelFrame(main_pane, text=" Controls & Terminal Output ", padding=15, width=380)
        right_panel.pack(side=tk.RIGHT, fill=tk.BOTH, padx=(10, 0))
        right_panel.pack_propagate(False)
 
        ttk.Label(right_panel, text="Enter Jira Keys (comma/space separated):", font=("Segoe UI", 9, "bold")).pack(anchor=tk.W, pady=(0, 5))
        self.jira_input = tk.Entry(right_panel, font=("Segoe UI", 10), bg="#27272a", fg="#f4f4f5", insertbackground="#f4f4f5", bd=1, relief=tk.SOLID, highlightthickness=1, highlightbackground="#3f3f46", highlightcolor="#0d9488")
        self.jira_input.pack(fill=tk.X, pady=(0, 10))

        # Checkbox for showstopper
        self.showstopper_var = tk.BooleanVar(value=True)
        self.showstopper_cb = ttk.Checkbutton(right_panel, text="Showstopper for entire system", variable=self.showstopper_var)
        self.showstopper_cb.pack(anchor=tk.W, pady=(0, 15))

        btn_row1 = ttk.Frame(right_panel)
        btn_row1.pack(fill=tk.X, pady=(0, 10))
        
        add_btn = ttk.Button(btn_row1, text="➕ Add Jiras", style="Action.TButton", command=self.trigger_add)
        add_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))

        sync_btn = ttk.Button(btn_row1, text="🔄 Sync Tracker", style="Sync.TButton", command=self.trigger_sync)
        sync_btn.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(5, 0))

        btn_row2 = ttk.Frame(right_panel)
        btn_row2.pack(fill=tk.X, pady=(0, 10))

        remove_btn = ttk.Button(btn_row2, text="❌ Remove Jiras", style="Remove.TButton", command=self.trigger_remove)
        remove_btn.pack(fill=tk.X, expand=True)

        open_btn = ttk.Button(right_panel, text="📖 Open Tracker Confluence Page", style="Open.TButton", command=self.trigger_open)
        open_btn.pack(fill=tk.X, pady=(0, 20))

        ttk.Label(right_panel, text="Terminal Logs:", font=("Segoe UI", 9, "bold")).pack(anchor=tk.W, pady=(5, 5))
        self.console = scrolledtext.ScrolledText(right_panel, bg="#27272a", fg="#cbd5e1", font=("Consolas", 9), insertbackground="white", bd=1, relief=tk.SOLID)
        self.console.pack(fill=tk.BOTH, expand=True)
        self.console.insert(tk.END, "Downtime Tracker UI Ready.\n")
        self.console.configure(state=tk.DISABLED)

    def log(self, msg):
        self.console.configure(state=tk.NORMAL)
        self.console.insert(tk.END, msg + "\n")
        self.console.see(tk.END)
        self.console.configure(state=tk.DISABLED)

    def trigger_open(self):
        open_confluence_page(self.log)

    def show_slot_details(self, slot, event_type):
        details_win = tk.Toplevel(self.root)
        details_win.title(f"{event_type} Ticket Details")
        details_win.geometry("500x350")
        details_win.configure(bg="#18181b")

        lbl_color = "#be123c" if "Showstopper" in event_type else "#b45309"
        title_lbl = tk.Label(details_win, text=f"{event_type} Event Jiras", font=("Segoe UI", 12, "bold"), fg=lbl_color, bg="#18181b")
        title_lbl.pack(pady=10)

        txt = scrolledtext.ScrolledText(details_win, bg="#27272a", fg="#f4f4f5", font=("Segoe UI", 10), padx=10, pady=10)
        txt.pack(fill=tk.BOTH, expand=True, padx=15, pady=(0, 15))

        for idx, details in enumerate(slot["details"], 1):
            txt.insert(tk.END, f"{idx}. Ticket: {details['key']}\n")
            txt.insert(tk.END, f"   Time Range: {details['start_time']} - {details['end_time']}\n")
            txt.insert(tk.END, f"   Summary: {details['summary']}\n")
            txt.insert(tk.END, "-"*50 + "\n")

        txt.configure(state=tk.DISABLED)

    def show_open_jiras(self):
        if not self.open_jiras_data:
            messagebox.showinfo("Open Jiras", "There are currently no open Jiras on the Downtime Tracker.")
            return

        open_win = tk.Toplevel(self.root)
        open_win.title("Active Open Jiras")
        open_win.geometry("520x380")
        open_win.configure(bg="#18181b")

        title_lbl = tk.Label(open_win, text="Active Open Jiras in Tracker", font=("Segoe UI", 12, "bold"), fg="#b45309", bg="#18181b")
        title_lbl.pack(pady=10)

        txt = scrolledtext.ScrolledText(open_win, bg="#27272a", fg="#f4f4f5", font=("Segoe UI", 10), padx=10, pady=10)
        txt.pack(fill=tk.BOTH, expand=True, padx=15, pady=(0, 15))

        for idx, jira in enumerate(self.open_jiras_data, 1):
            txt.insert(tk.END, f"{idx}. Key: {jira['key']} ({jira['type']})\n")
            txt.insert(tk.END, f"   Summary: {jira['summary']}\n")
            txt.insert(tk.END, f"   Active Duration: {jira['duration']}\n")
            txt.insert(tk.END, "-"*50 + "\n")

        txt.configure(state=tk.DISABLED)

    def render_canvas_timelines(self, data):
        for widget in self.timeline_container.winfo_children():
            widget.destroy()

        for idx, day in enumerate(data["days"]):
            row = tk.Frame(self.timeline_container, bg="#18181b", pady=4)
            row.pack(fill=tk.X)

            lbl_str = f"{day['date']} ({day['day_name']})"
            tk.Label(row, text=lbl_str, bg="#18181b", fg="#f4f4f5", width=12, anchor=tk.W, font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
            
            dur_color = "#be123c" if day["effective_downtime_hours"] > 0 else "#0d9488"
            dur_str = day["effective_downtime_text"] if day["effective_downtime_hours"] > 0 else "Clean"
            tk.Label(row, text=dur_str, bg="#18181b", fg=dur_color, width=10, anchor=tk.W, font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)

            canvas = tk.Canvas(row, height=18, bg="#27272a", highlightthickness=1, highlightbackground="#3f3f46")
            canvas.pack(fill=tk.X, expand=True, side=tk.LEFT, padx=10)

            canvas.update()
            c_width = canvas.winfo_width()
            if c_width <= 1: 
                c_width = 450
            
            # Draw vertical ticks
            for h in range(1, 24):
                x = (h / 24.0) * c_width
                canvas.create_line(x, 0, x, 18, fill="#3f3f46")

            # Draw partial downtime blocks (muted orange/bronze)
            for slot in day["timeline_partial"]:
                x_start = slot["start_pct"] * c_width
                x_end = slot["end_pct"] * c_width
                rect_id = canvas.create_rectangle(x_start, 0, x_end, 18, fill="#b45309", outline="")
                canvas.tag_bind(rect_id, "<Button-1>", lambda event, s=slot: self.show_slot_details(s, "Partial Outage"))

            # Draw showstopper downtime blocks (muted red/burgundy)
            for slot in day["timeline_showstopper"]:
                x_start = slot["start_pct"] * c_width
                x_end = slot["end_pct"] * c_width
                rect_id = canvas.create_rectangle(x_start, 0, x_end, 18, fill="#be123c", outline="")
                canvas.tag_bind(rect_id, "<Button-1>", lambda event, s=slot: self.show_slot_details(s, "Showstopper Outage"))

    def trigger_refresh(self):
        def task():
            try:
                data = calculate_dashboard_data(self.log)
                self.uptime_val.set(data["weekly"]["weekly_uptime_text"])
                self.downtime_val.set(data["weekly"]["weekly_downtime_text"])
                self.open_val.set(str(data["weekly"]["open_jiras_count"]))
                
                self.open_jiras_data = data["weekly"]["open_jiras_list"]
                
                self.root.after(0, lambda: self.render_canvas_timelines(data))
            except Exception as e:
                self.log(f"Error updating analytics dashboard: {e}")
        
        threading.Thread(target=task, daemon=True).start()

    def trigger_add(self):
        keys_str = self.jira_input.get()
        keys = [k.strip() for k in re.split(r'[\s,]+', keys_str) if k.strip()]
        if not keys:
            messagebox.showwarning("No Input", "Please enter at least one Jira key to add.")
            return
            
        is_showstopper = self.showstopper_var.get()
        self.jira_input.delete(0, tk.END)
        self.log(f"\n[ACTION] Adding tickets to tracker (Showstopper={is_showstopper}): {keys}...")
        
        def task():
            try:
                add_jiras(keys, is_showstopper, self.log)
                self.trigger_refresh()
            except Exception as e:
                self.log(f"Error executing add: {e}")
        
        threading.Thread(target=task, daemon=True).start()

    def trigger_sync(self):
        self.log("\n[ACTION] Syncing Tracker open entries with Jira...")
        
        def task():
            try:
                sync_jiras(self.log)
                self.trigger_refresh()
            except Exception as e:
                self.log(f"Error executing sync: {e}")
                
        threading.Thread(target=task, daemon=True).start()

    def trigger_remove(self):
        keys_str = self.jira_input.get()
        keys = [k.strip() for k in re.split(r'[\s,]+', keys_str) if k.strip()]
        if not keys:
            messagebox.showwarning("No Input", "Please enter at least one Jira key to remove.")
            return
            
        self.jira_input.delete(0, tk.END)
        self.log(f"\n[ACTION] Removing tickets from tracker: {keys}...")
        
        def task():
            try:
                remove_jiras(keys, self.log)
                self.trigger_refresh()
            except Exception as e:
                self.log(f"Error executing remove: {e}")
        
        threading.Thread(target=task, daemon=True).start()

def main():
    parser = argparse.ArgumentParser(description="Confluence Downtime Tracker & Visual Dashboard Utility")
    parser.add_argument("--add", nargs="+", help="Jira key(s) to add to the downtime tracker")
    parser.add_argument("--remove", nargs="+", help="Jira key(s) to remove from the downtime tracker")
    parser.add_argument("--sync", action="store_true", help="Sync open Jira tickets on the tracker and update downtime")
    parser.add_argument("--open", action="store_true", help="Open the Confluence Downtime Tracker page in a web browser")
    
    if len(sys.argv) > 1:
        args = parser.parse_args()
        if args.add:
            add_jiras(args.add)
        if args.remove:
            remove_jiras(args.remove)
        if args.sync:
            sync_jiras()
        if args.open:
            open_confluence_page()
    else:
        # Launch Tkinter GUI
        if GUI_AVAILABLE:
            root = tk.Tk()
            app = DowntimeTrackerUI(root)
            root.mainloop()
        else:
            print("Tkinter GUI not available. Please run with --add or --sync args.")
            parser.print_help()
            sys.exit(1)

if __name__ == "__main__":
    main()
