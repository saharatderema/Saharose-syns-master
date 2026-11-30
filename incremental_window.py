# -*- coding: utf-8 -*-
"""
incremental_window.py - แผง "ส่งเฉพาะที่อัปเดต (ราย รพ.สต.)" ที่ฝังอยู่ในแท็บของหน้าควบคุม

ลำดับการทำงาน 3 ขั้นตอน: ตรวจเช็ก/นับ → ส่งเข้าฐานอำเภอ → ส่งขึ้น Cloud DB (Host DB)
ข้อความความคืบหน้าทั้งหมดส่งไปแสดงที่กล่องประมวลผลร่วมด้านล่างของหน้าควบคุม
"""
import threading
import tkinter as tk
from datetime import datetime, timedelta
import logging

from ui_theme import (
    Colors, FONTS, Icons, Spacing, VSpacing,
    add_tooltip, create_caption_label, create_card_section,
    create_ghost_button, create_info_button, create_muted_label,
    create_small_button, create_success_button, create_teal_button,
    ctk_widgets as ttk,
)
from sync_engine import (
    check_vpn_port, get_hospital_port, load_config,
    preview_incremental_counts, sync_incremental_to_cloud,
    sync_incremental_to_district,
)

# ไอคอนวงกลมสี (🟢/🔴) แสดงผลเพี้ยนเป็นลายแถบใน Tk บน Windows จึงใช้สัญลักษณ์สีเดียว
VPN_ON = "✔ ออนไลน์"
VPN_OFF = "✖ ออฟไลน์"
COL_SELECT, COL_CODE, COL_NAME, COL_VPN = 0, 1, 2, 3
COL_JHCIS, COL_DISTRICT_STATUS, COL_DISTRICT_NEW, COL_CLOUD_STATUS = 4, 5, 6, 7


class IncrementalSyncPanel:
    """แผงส่งข้อมูลอัปเดต: ตัวกรองเวลา → ตารางเลือก รพ.สต. → 3 ปุ่มทีละขั้นตอน."""

    def __init__(self, parent, app):
        self.app = app
        self.frame = ttk.Frame(parent)
        self.frame.pack(fill=tk.BOTH, expand=True)
        self._busy = False
        self._closed = False
        self._state_lock = threading.Lock()
        self._selected_iids = set()
        self._iid_to_hospital = {}
        self._code_to_iid = {}
        self.time_mode_var = tk.StringVar(value="days")
        self.days_var = tk.StringVar(value="3")
        self.summary_var = tk.StringVar(
            value="ยังไม่ได้ตรวจเช็ก — เริ่มที่ขั้นที่ 1 เพื่อดูจำนวนเรคคอร์ดใหม่"
        )
        self.frame.bind(
            "<Destroy>",
            lambda event: setattr(self, "_closed", True)
            if event.widget is self.frame else None,
            add="+",
        )
        # ลำดับการ pack: ตัวกรอง (บน) → ปุ่มดำเนินการ (ล่าง ไม่ถูกตัด) → ตาราง (กลาง ขยายตามพื้นที่)
        self._build_filter()
        self._build_actions()
        self._build_table()
        self.reload_hospitals()

    # ------------------------------------------------------------------
    # สร้างหน้าจอ
    # ------------------------------------------------------------------
    def _build_filter(self):
        card = create_card_section(
            self.frame,
            title=f"{Icons.FILTER} ขั้นเตรียม ก)  เลือกช่วงเวลาที่ถือว่า \"อัปเดต\" (เทียบ d_update)",
            padding=Spacing.SM,
        )
        card.pack(fill=tk.X, pady=(0, VSpacing.XS))
        row = ttk.Frame(card)
        row.pack(fill=tk.X, pady=VSpacing.XXS)
        ttk.Radiobutton(
            row, text="วันนี้", variable=self.time_mode_var, value="today"
        ).pack(side=tk.LEFT, padx=(0, Spacing.SM))
        ttk.Radiobutton(
            row, text="ย้อนหลัง", variable=self.time_mode_var, value="days"
        ).pack(side=tk.LEFT)
        ttk.Entry(row, width=4, textvariable=self.days_var).pack(
            side=tk.LEFT, padx=4
        )
        create_muted_label(row, text="วัน").pack(
            side=tk.LEFT, padx=(0, Spacing.SM)
        )
        last_radio = ttk.Radiobutton(
            row, text="ตั้งแต่ซิงค์ครั้งล่าสุด",
            variable=self.time_mode_var, value="last_sync",
        )
        last_radio.pack(side=tk.LEFT, padx=(0, Spacing.SM))
        add_tooltip(
            last_radio,
            "ใช้เวลาที่ส่งขึ้น Cloud DB สำเร็จครั้งล่าสุดจากหน้านี้\n"
            "ถ้ายังไม่เคยส่ง จะใช้ 00:00 ของวันนี้",
        )
        self._last_sync_label = create_caption_label(row, text="")
        self._last_sync_label.pack(side=tk.RIGHT)
        self._refresh_last_sync_text()

    def _refresh_last_sync_text(self):
        last = load_config().get("last_incremental_sync_at")
        text = f"ซิงค์ล่าสุด: {last.replace('T', ' ')}" if last else "ยังไม่เคยซิงค์จากหน้านี้"
        try:
            self._last_sync_label.configure(text=text)
        except (tk.TclError, RuntimeError):
            pass

    def _build_actions(self):
        card = create_card_section(
            self.frame,
            title="ดำเนินการทีละขั้นตอน  (เริ่มที่ขั้นที่ 1 เสมอ)",
            padding=Spacing.SM,
        )
        card.pack(side=tk.BOTTOM, fill=tk.X, pady=(0, VSpacing.XS))
        bar = ttk.Frame(card)
        bar.pack(fill=tk.X)
        self.btn_preview = create_info_button(
            bar, text="🔍 ขั้นที่ 1  ตรวจเช็กข้อมูลใหม่",
            command=self._run_preview, height=46,
        )
        self.btn_preview.pack(side=tk.LEFT, fill=tk.X, expand=True)
        create_muted_label(bar, text="➜").pack(side=tk.LEFT, padx=6)
        self.btn_district = create_teal_button(
            bar, text="📥 ขั้นที่ 2  ส่งเข้าฐานอำเภอ",
            command=self._run_district, height=46,
        )
        self.btn_district.pack(side=tk.LEFT, fill=tk.X, expand=True)
        create_muted_label(bar, text="➜").pack(side=tk.LEFT, padx=6)
        self.btn_cloud = create_success_button(
            bar, text="☁️ ขั้นที่ 3  ส่งขึ้น Cloud DB",
            command=self._run_cloud, height=46,
        )
        self.btn_cloud.pack(side=tk.LEFT, fill=tk.X, expand=True)
        add_tooltip(self.btn_preview, "นับเรคคอร์ดที่เปลี่ยนแปลง ยังไม่ย้ายข้อมูล")
        add_tooltip(self.btn_district, "ดึงเฉพาะเรคคอร์ดใหม่จาก JHCIS เข้าฐานอำเภอ")
        add_tooltip(self.btn_cloud, "ส่งเรคคอร์ดใหม่ของ รพ.สต. ที่เลือกขึ้น Host DB")
        create_muted_label(card, textvariable=self.summary_var).pack(
            anchor=tk.W, pady=(VSpacing.XS, 0)
        )

    def _build_table(self):
        card = create_card_section(
            self.frame,
            title=f"{Icons.LIST} ขั้นเตรียม ข)  เลือกสถานบริการ (คลิกช่อง \"เลือก\" เพื่อสลับ ✓/✗)",
            padding=Spacing.SM,
        )
        card.pack(fill=tk.BOTH, expand=True, pady=(0, VSpacing.XS))
        card.rowconfigure(1, weight=1)
        card.columnconfigure(0, weight=1)

        toolbar = ttk.Frame(card)
        toolbar.grid(row=0, column=0, columnspan=2, sticky=tk.EW, pady=(0, 4))
        create_small_button(
            toolbar, text="☑️ เลือกทั้งหมด", variant="Secondary",
            command=self._select_all,
        ).pack(side=tk.LEFT, padx=(0, 4))
        create_small_button(
            toolbar, text="⬜ ยกเลิกทั้งหมด", variant="Ghost",
            command=self._clear_all,
        ).pack(side=tk.LEFT, padx=(0, 4))
        self.selected_count_var = tk.StringVar(value="")
        create_muted_label(toolbar, textvariable=self.selected_count_var).pack(
            side=tk.RIGHT
        )

        columns = (
            "select", "code", "name", "vpn", "jhcis_new",
            "district_status", "district_new", "cloud_status",
        )
        self.tree = ttk.Treeview(
            card, columns=columns, show="headings", selectmode="none",
            style="Treeview", height=3,
        )
        # หัวคอลัมน์ใช้ฟอนต์ตัวหนา 15pt กว้างกว่าเนื้อหา ต้องเผื่อให้พอ ไม่งั้นถูกตัด
        headings = (
            ("เลือก", 60), ("รหัส", 65), ("ชื่อสถานพยาบาล", 130),
            ("VPN", 105), ("ใหม่ใน JHCIS", 125), ("ส่งเข้าอำเภอ", 120),
            ("รอส่งขึ้น Cloud", 135), ("ส่งเข้า Cloud DB", 145),
        )
        left_aligned = ("name", "district_status", "cloud_status")
        for column, (title, width) in zip(columns, headings):
            self.tree.heading(column, text=title)
            self.tree.column(
                column, width=width, minwidth=width, stretch=False,
                anchor=tk.W if column in left_aligned else tk.CENTER,
            )
        self.tree.column("name", stretch=True)
        self.tree.grid(row=1, column=0, sticky=tk.NSEW)
        scrollbar = ttk.Scrollbar(card, orient="vertical", command=self.tree.yview)
        scrollbar.grid(row=1, column=1, sticky=tk.NS)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.bind("<Button-1>", self._on_tree_click)

    # ------------------------------------------------------------------
    # ข้อมูลตาราง
    # ------------------------------------------------------------------
    def reload_hospitals(self):
        """โหลดรายชื่อ รพ.สต. ใหม่จาก config (เรียกซ้ำได้หลังแก้รายชื่อ)."""
        previous = {
            self._iid_to_hospital[iid].get("code") for iid in self._selected_iids
        }
        first_load = not self._iid_to_hospital
        for item in self.tree.get_children():
            self.tree.delete(item)
        self._selected_iids.clear()
        self._iid_to_hospital.clear()
        self._code_to_iid.clear()
        for index, hospital in enumerate(self.app.config.get("hospitals", [])):
            code = str(hospital.get("code", "")).strip()
            iid = f"h{index}"
            chosen = (
                bool(hospital.get("selected", False)) if first_load
                else code in previous
            )
            self.tree.insert(
                "", tk.END, iid=iid,
                values=("✓" if chosen else "✗", code, hospital.get("name", ""),
                        "⏳ ตรวจสอบ...", "", "", "", ""),
            )
            self._iid_to_hospital[iid] = dict(hospital)
            self._code_to_iid[code] = iid
            if chosen:
                self._selected_iids.add(iid)
        self._update_selected_count()
        self.refresh_vpn_async()

    def refresh_vpn_async(self):
        targets = list(self._iid_to_hospital.items())

        def _run():
            for iid, hospital in targets:
                try:
                    ok = check_vpn_port(
                        hospital.get("ip", ""), get_hospital_port(hospital),
                        timeout=2,
                    )
                except Exception:
                    ok = False
                self._set_cell(iid, COL_VPN, VPN_ON if ok else VPN_OFF)

        threading.Thread(target=_run, daemon=True).start()

    def _selected_hospitals(self):
        return [
            self._iid_to_hospital[iid]
            for iid in self.tree.get_children()
            if iid in self._selected_iids
        ]

    def _update_selected_count(self):
        total = len(self._iid_to_hospital)
        self.selected_count_var.set(
            f"เลือกแล้ว {len(self._selected_iids)} / {total} แห่ง"
        )

    def _set_cell_by_code(self, code, column, value):
        iid = self._code_to_iid.get(str(code).strip())
        if iid:
            self._set_cell(iid, column, value)

    def _set_cell(self, iid, column, value):
        if self._closed:
            return
        try:
            self.frame.after(0, lambda: self._apply_cell(iid, column, value))
        except (tk.TclError, RuntimeError):
            pass

    def _apply_cell(self, iid, column, value):
        try:
            if self.tree.exists(iid):
                values = list(self.tree.item(iid, "values"))
                values[column] = value
                self.tree.item(iid, values=values)
        except (tk.TclError, RuntimeError):
            pass

    def _on_tree_click(self, event):
        try:
            if self.tree.identify("region", event.x, event.y) != "cell":
                return
            if self.tree.identify_column(event.x) != "#1":
                return
            iid = self.tree.identify_row(event.y)
            if not iid:
                return
            if iid in self._selected_iids:
                self._selected_iids.discard(iid)
                self._apply_cell(iid, COL_SELECT, "✗")
            else:
                self._selected_iids.add(iid)
                self._apply_cell(iid, COL_SELECT, "✓")
            self._update_selected_count()
        except (tk.TclError, RuntimeError):
            pass

    def _select_all(self):
        self._selected_iids.update(self.tree.get_children())
        self._repaint_marks()

    def _clear_all(self):
        self._selected_iids.clear()
        self._repaint_marks()

    def _repaint_marks(self):
        for iid in self.tree.get_children():
            self._apply_cell(
                iid, COL_SELECT, "✓" if iid in self._selected_iids else "✗"
            )
        self._update_selected_count()

    # ------------------------------------------------------------------
    # ตัวกรองเวลา
    # ------------------------------------------------------------------
    def _midnight(self):
        return datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

    def _days_value(self):
        try:
            return max(1, min(365, int(self.days_var.get().strip() or "3")))
        except ValueError:
            return 3

    def _compute_cutoff(self):
        mode = self.time_mode_var.get()
        if mode == "today":
            return self._midnight()
        if mode == "last_sync":
            last = load_config().get("last_incremental_sync_at")
            if last:
                try:
                    return datetime.fromisoformat(str(last))
                except ValueError:
                    pass
            return self._midnight()
        return datetime.now() - timedelta(days=self._days_value())

    def _current_days_back(self):
        mode = self.time_mode_var.get()
        if mode == "today":
            return 1
        if mode == "last_sync":
            return max(1, (datetime.now() - self._compute_cutoff()).days + 1)
        return self._days_value()

    def _mode_label(self):
        mode = self.time_mode_var.get()
        if mode == "today":
            return "วันนี้"
        if mode == "last_sync":
            return "ตั้งแต่ซิงค์ครั้งล่าสุด"
        return f"ย้อนหลัง {self._days_value()} วัน"

    # ------------------------------------------------------------------
    # สถานะ / log (ส่งไปกล่องประมวลผลร่วมของแอปหลัก)
    # ------------------------------------------------------------------
    def is_busy(self):
        return bool(self._busy)

    def _log(self, message, *_args, error=False):
        if self._closed:
            return
        level = logging.ERROR if error else logging.INFO
        try:
            self.app._queue_process_monitor(f"[อัปเดต] {message}", level)
        except Exception:
            pass

    def _set_summary(self, text):
        if self._closed:
            return
        try:
            self.frame.after(0, lambda: self.summary_var.set(text))
        except (tk.TclError, RuntimeError):
            pass

    def _notify_result(self, title, summary, details, success):
        if self._closed:
            return
        try:
            self.frame.after(
                0,
                self.app._show_sync_result_popup,
                title,
                summary,
                details,
                success,
            )
        except (tk.TclError, RuntimeError) as error:
            self._log(f"แสดง Popup สรุปผลไม่สำเร็จ: {error}", error=True)

    def _report_setup_failure(self, task_label, error):
        summary = f"เตรียม{task_label}ไม่สำเร็จ: {error}"
        self._set_summary(summary)
        self._log(summary, error=True)
        self._notify_result(f"ผล{task_label}", summary, [str(error)], False)

    def _set_busy(self, state):
        def _apply():
            new_state = tk.DISABLED if state else tk.NORMAL
            for button in (self.btn_preview, self.btn_district, self.btn_cloud):
                try:
                    button.configure(state=new_state)
                except (tk.TclError, RuntimeError):
                    pass

        if self._closed:
            return
        try:
            self.frame.after(0, _apply)
        except (tk.TclError, RuntimeError):
            pass

    def _begin_task(self, worker, use_lock=True, task_label="การซิงค์"):
        """เริ่มงานเบื้องหลังแบบปลอดภัย: กันกดซ้ำ ใช้ล็อกร่วมกับแอป และคืนล็อกเสมอ."""
        if not self._selected_hospitals():
            message = "กรุณาเลือกสถานบริการอย่างน้อย 1 แห่ง"
            self._log(message, error=True)
            self._notify_result(
                f"ไม่สามารถเริ่ม{task_label}", message, [message], False
            )
            return False
        with self._state_lock:
            if self._busy:
                message = "มีงานในแท็บนี้กำลังทำงาน กรุณารอให้เสร็จก่อน"
                self._log(message, error=True)
                self._notify_result(
                    f"ไม่สามารถเริ่ม{task_label}", message, [message], False
                )
                return False
            if use_lock and not self.app.sync_lock.acquire(blocking=False):
                message = "มีงานซิงค์อื่นทำงานอยู่ กรุณารอให้เสร็จก่อน"
                self._log(message, error=True)
                self._notify_result(
                    f"ไม่สามารถเริ่ม{task_label}", message, [message], False
                )
                return False
            self._busy = True

        def _release():
            if use_lock:
                try:
                    self.app.sync_lock.release()
                except RuntimeError:
                    pass
            with self._state_lock:
                self._busy = False
            self._set_busy(False)

        def _runner():
            try:
                worker()
            except Exception as error:
                self._log(f"เกิดข้อผิดพลาด: {error}", error=True)
                self._notify_result(
                    f"ผล{task_label}",
                    f"{task_label} ล้มเหลว: {error}",
                    [str(error)],
                    False,
                )
            finally:
                _release()

        self._set_busy(True)
        try:
            threading.Thread(target=_runner, daemon=True).start()
        except RuntimeError as error:
            _release()
            self._log(f"เริ่มงานไม่สำเร็จ: {error}", error=True)
            self._notify_result(
                f"เริ่ม{task_label}ไม่สำเร็จ",
                f"เริ่ม{task_label}ไม่สำเร็จ: {error}",
                [str(error)],
                False,
            )
            return False
        return True

    # ------------------------------------------------------------------
    # ขั้นที่ 1: ตรวจเช็กข้อมูลใหม่ (อ่านอย่างเดียว ไม่ใช้ sync_lock)
    # ------------------------------------------------------------------
    def _run_preview(self):
        try:
            selected = self._selected_hospitals()
            cutoff = self._compute_cutoff()
            days_back = self._current_days_back()
            label = self._mode_label()
            config = load_config()
        except Exception as error:
            self._report_setup_failure("ตรวจเช็กข้อมูลอัปเดต", error)
            return

        def _worker():
            self._log(
                f"🔍 ตรวจเช็กข้อมูลใหม่ ({label}) ตั้งแต่ "
                f"{cutoff.strftime('%Y-%m-%d %H:%M')}"
            )
            online = []
            for hospital in selected:
                code = str(hospital.get("code", "")).strip()
                try:
                    ok = check_vpn_port(
                        hospital.get("ip", ""), get_hospital_port(hospital), timeout=2
                    )
                except Exception:
                    ok = False
                self._set_cell_by_code(code, COL_VPN, VPN_ON if ok else VPN_OFF)
                if ok:
                    online.append(hospital)
                else:
                    self._set_cell_by_code(code, COL_JHCIS, "VPN ออฟไลน์")
                    self._log(f"[{code}] VPN ออฟไลน์ ข้ามการตรวจเช็ก", error=True)
            if not online:
                summary = "ไม่มี รพ.สต. ที่ VPN ออนไลน์ — ตรวจเช็กไม่ได้"
                details = [
                    f"{hospital.get('code', '')} / {hospital.get('name', '')}: "
                    "VPN ออฟไลน์ จึงไม่ได้ตรวจเช็กข้อมูล"
                    for hospital in selected
                ]
                self._set_summary(summary)
                self._log(summary, error=True)
                self._notify_result(
                    "ผลการตรวจเช็กข้อมูลอัปเดต",
                    summary,
                    details,
                    False,
                )
                return
            result = preview_incremental_counts(
                online, days_back, progress_callback=self._log,
                cutoff=cutoff, config=config,
            )
            for code, counts in result["counts"].items():
                self._set_cell_by_code(code, COL_JHCIS, str(counts["jhcis"]))
                self._set_cell_by_code(code, COL_DISTRICT_NEW, str(counts["district"]))
            summary = (
                f"พบใหม่ใน JHCIS {result['total_jhcis']:,} เรคคอร์ด | "
                f"รอส่งขึ้น Cloud {result['total_district']:,} เรคคอร์ด"
            )
            online_codes = {
                str(hospital.get("code", "")).strip() for hospital in online
            }
            details = [
                f"ช่วงข้อมูล: {label} (ตั้งแต่ {cutoff.strftime('%Y-%m-%d %H:%M')})"
            ]
            for hospital in selected:
                code = str(hospital.get("code", "")).strip()
                name = hospital.get("name", code)
                if code not in online_codes:
                    details.append(
                        f"{code} / {name}: VPN ออฟไลน์ — ข้ามการตรวจเช็ก"
                    )
                    continue
                counts = result["counts"].get(
                    code, {"jhcis": 0, "district": 0}
                )
                details.append(
                    f"{code} / {name}: JHCIS ใหม่={counts['jhcis']:,}; "
                    f"รอส่งขึ้น Cloud={counts['district']:,}"
                )
            details.extend(result.get("errors", []))
            if result.get("errors"):
                summary += f"; ตรวจพบข้อผิดพลาด {len(result['errors'])} รายการ"
            if len(online) < len(selected):
                summary += f"; VPN ออฟไลน์ {len(selected) - len(online)} แห่ง"
            self._set_summary(summary)
            self._log(f"✅ สรุป: {summary}")
            self._notify_result(
                "ผลการตรวจเช็กข้อมูลอัปเดต",
                summary,
                details,
                not result.get("errors") and len(online) == len(selected),
            )

        self._begin_task(
            _worker, use_lock=False, task_label="ตรวจเช็กข้อมูลอัปเดต"
        )

    # ------------------------------------------------------------------
    # ขั้นที่ 2: ส่งเข้าฐานอำเภอ
    # ------------------------------------------------------------------
    def _run_district(self):
        try:
            selected = self._selected_hospitals()
            cutoff = self._compute_cutoff()
            days_back = self._current_days_back()
            label = self._mode_label()
            config = load_config()
        except Exception as error:
            self._report_setup_failure("ส่งข้อมูลเข้าฐานอำเภอ", error)
            return

        def _worker():
            self._log(f"📥 เริ่มส่งเข้าฐานอำเภอ ({label})")
            for hospital in selected:
                self._set_cell_by_code(hospital.get("code", ""), COL_DISTRICT_STATUS, "กำลังส่ง...")
            result = sync_incremental_to_district(
                selected, days_back, progress_callback=self._log,
                cutoff=cutoff, config=config,
            )
            for code, item in result["results"].items():
                self._set_cell_by_code(
                    code, COL_DISTRICT_STATUS,
                    f"✅ สำเร็จ {item['sent']:,} แถว" if item["ok"]
                    else f"❌ {item['msg']}",
                )
            completed = sum(
                bool(item.get("ok")) for item in result["results"].values()
            )
            total = len(result["results"])
            success = completed == total
            summary = (
                f"ส่งเข้าฐานอำเภอสำเร็จ {completed}/{total} แห่ง "
                f"รวม {result['total_sent']:,} แถว"
            )
            if not success:
                summary += " (มีรายการล้มเหลว)"
            names = {
                str(hospital.get("code", "")).strip(): hospital.get("name", "")
                for hospital in selected
            }
            details = [
                f"{code} / {names.get(code, '')}: "
                f"{'สำเร็จ' if item.get('ok') else 'ล้มเหลว'} "
                f"{item.get('sent', 0):,} แถว — {item.get('msg', '')}"
                for code, item in result["results"].items()
            ]
            self._set_summary(summary)
            self._log(f"✅ สรุป: {summary}")
            self._notify_result(
                "ผลการส่งข้อมูลเข้าฐานอำเภอ",
                summary,
                details,
                success,
            )

        self._begin_task(_worker, task_label="ส่งข้อมูลเข้าฐานอำเภอ")

    # ------------------------------------------------------------------
    # ขั้นที่ 3: ส่งจากอำเภอเข้า Cloud DB
    # ------------------------------------------------------------------
    def _run_cloud(self):
        try:
            selected = self._selected_hospitals()
            cutoff = self._compute_cutoff()
            days_back = self._current_days_back()
            label = self._mode_label()
            config = load_config()
        except Exception as error:
            self._report_setup_failure("ส่งข้อมูลขึ้น Cloud DB", error)
            return

        def _worker():
            self._log(f"☁️ เริ่มส่งขึ้น Cloud DB เฉพาะที่เลือก ({label})")
            for hospital in selected:
                self._set_cell_by_code(hospital.get("code", ""), COL_CLOUD_STATUS, "กำลังส่ง...")
            try:
                result = sync_incremental_to_cloud(
                    selected, days_back, progress_callback=self._log,
                    cutoff=cutoff, config=config,
                )
            except Exception:
                for hospital in selected:
                    self._set_cell_by_code(hospital.get("code", ""), COL_CLOUD_STATUS, "❌ ผิดพลาด")
                raise
            for code, item in result["results"].items():
                self._set_cell_by_code(
                    code, COL_CLOUD_STATUS, ("✅ " if item["ok"] else "❌ ") + item["msg"]
                )
            names = {
                str(hospital.get("code", "")).strip(): hospital.get("name", "")
                for hospital in selected
            }
            details = [
                f"{code} / {names.get(code, '')}: "
                f"{'สำเร็จ' if item.get('ok') else 'ล้มเหลว'} — "
                f"{item.get('msg', '')}"
                for code, item in result["results"].items()
            ]
            if result["all_ok"]:
                summary = f"ส่งขึ้น Cloud DB สำเร็จรวม {result['total_sent']:,} แถว"
                self._set_summary(summary)
                self._log(f"✅ สรุป: {summary}")
                try:
                    self.frame.after(0, self._refresh_last_sync_text)
                except (tk.TclError, RuntimeError):
                    pass
            else:
                summary = (
                    "ส่งขึ้น Cloud DB ไม่สำเร็จบางงาน "
                    f"(ส่งได้รวม {result['total_sent']:,} แถว)"
                )
                self._set_summary(summary)
                self._log("ส่งขึ้น Cloud DB ไม่สำเร็จบางงาน", error=True)
            self._notify_result(
                "ผลการส่งข้อมูลขึ้น Cloud DB",
                summary,
                details,
                result["all_ok"],
            )

        self._begin_task(_worker, task_label="ส่งข้อมูลขึ้น Cloud DB")

