"""Tk presentation for the dispatch planner."""
import json
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from dispatch_core import FIELDS, inputs, calculate


class DispatchDesk(ttk.Frame):
    def __init__(self, root):
        super().__init__(root, padding=18)
        root.title("冷链转运调度台 · Retro")
        root.geometry("980x720")
        root.minsize(800, 590)
        self.pack(fill="both", expand=True)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(2, weight=1)
        self.vars = {}
        self.plan = None
        self.history = []
        self.generation = 0
        self.busy = False
        self.status = tk.StringVar(value="示例参数已载入。请替换为实测数据后计算。")
        ttk.Label(self, text="冷链转运调度台", font=("Microsoft YaHei UI", 20, "bold")).grid(
            row=0, column=0, sticky="w")
        bar = ttk.Frame(self)
        bar.grid(row=0, column=1, sticky="e")
        for label, cmd in [("打开任务", self.open_task), ("保存任务", self.save_task)]:
            ttk.Button(bar, text=label, command=cmd).pack(side="left", padx=3)
        ttk.Separator(self).grid(row=1, column=0, columnspan=2, sticky="ew", pady=12)

        form = ttk.Frame(self)
        form.grid(row=2, column=0, sticky="nsw", padx=(0, 20))
        ttk.Label(form, text="输入参数", font=("Microsoft YaHei UI", 12, "bold")).pack(anchor="w")
        ttk.Label(form, text="所有时刻从开始清点计时，储量按整单位增配。").pack(anchor="w", pady=(2, 12))
        tabs = ttk.Notebook(form)
        tabs.pack(fill="x")
        for name, fields in FIELDS:
            tab = ttk.Frame(tabs, padding=12)
            tabs.add(tab, text=name)
            for row, (key, label, value) in enumerate(fields):
                var = tk.StringVar(value=value)
                self.vars[key] = var
                ttk.Label(tab, text=label).grid(row=row, column=0, sticky="w", pady=6)
                ttk.Entry(tab, textvariable=var, width=10).grid(row=row, column=1, sticky="e", padx=(12,0))
                var.trace_add("write", self.changed)
        self.run_button = ttk.Button(form, text="计算装载与调度方案", command=self.run)
        self.run_button.pack(fill="x", pady=12)
        ttk.Label(form, textvariable=self.status, wraplength=280).pack(anchor="w")
        ttk.Label(form, text="成功率和冷储量以输入模型为准。默认值为演示数据。", wraplength=270).pack(
            side="bottom", anchor="w")

        panel = ttk.Frame(self)
        panel.grid(row=2, column=1, sticky="nsew")
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(1, weight=1)
        header = ttk.Frame(panel)
        header.grid(row=0, column=0, sticky="ew")
        ttk.Label(header, text="装载建议", font=("Microsoft YaHei UI", 13, "bold")).pack(side="left")
        self.export_button = ttk.Button(header, text="导出调度单", command=self.export, state="disabled")
        self.export_button.pack(side="right")
        self.output = tk.Text(panel, height=10, width=35, padx=12, pady=12, relief="flat",
                              bg="#edf3f1", fg="#15352e", font=("Microsoft YaHei UI", 11), wrap="word")
        self.output.grid(row=1,column=0, sticky="nsew", pady=8)
        self.show_summary("计算后可查看储量门槛、运输方案成功率和调度单。")
        ttk.Label(panel, text="按实际结果查看下一步", font=("Microsoft YaHei UI", 12, "bold")).grid(
            row=2, column=0, sticky="w", pady=(10, 4))
        self.instruction = tk.StringVar()
        ttk.Label(panel, textvariable=self.instruction, wraplength=480, justify="left").grid(
            row=3, column=0, sticky="w")
        self.buttons = ttk.Frame(panel)
        self.buttons.grid(row=4, column=0, sticky="w", pady=6)
        self.back = ttk.Button(panel, text="返回上一步", command=self.previous, state="disabled")
        self.back.grid(row=5, column=0, sticky="w")

    def show_summary(self, text):
        self.output.configure(state="normal")
        self.output.delete("1.0","end")
        self.output.insert("1.0", text)
        self.output.configure(state="disabled")

    def changed(self, *_):
        self.generation += 1
        self.plan = None
        self.history = []
        self.export_button.configure(state="disabled")
        self.show_summary("参数已修改，请重新计算。")
        self.draw_step()
        self.status.set("参数已修改。")

    def raw(self):
        return {k: v.get() for k, v in self.vars.items()}

    def run(self):
        from queue import Queue, Empty
        from threading import Thread
        if self.busy:
            return
        generation, raw = self.generation, self.raw()
        self.busy = True
        self.run_button.configure(state="disabled")
        self.status.set("正在计算可达成功率和装载门槛…")
        queue = Queue()

        def compute():
            try:
                queue.put((calculate(raw), ""))
            except Exception as exc:
                queue.put((None, str(exc)))

        def receive():
            try:
                plan, error = queue.get_nowait()
            except Empty:
                self.after(50, receive)
                return
            self.busy = False
            self.run_button.configure(state="normal")
            if generation != self.generation:
                return
            if error:
                self.status.set(error)
                return
            self.plan = plan
            self.history = [0]
            self.show_summary(plan.summary)
            self.export_button.configure(state="normal")
            self.status.set("计算完成。可按观察结果查看分支，或导出完整调度单。")
            self.draw_step()

        Thread(target=compute, daemon=True).start()
        self.after(50, receive)

    def draw_step(self):
        for widget in self.buttons.winfo_children():
            widget.destroy()
        self.instruction.set("")
        self.back.configure(state="normal" if len(self.history)>1 else "disabled")
        if self.plan and self.history:
            text, options = self.plan.step(self.history[-1])
            self.instruction.set(text)
            for label, child in options:
                ttk.Button(self.buttons, text=label, command=lambda i=child: self.select(i)).pack(
                    side="left", padx=(0,5))

    def select(self, index):
        self.history.append(index)
        self.draw_step()

    def previous(self):
        if len(self.history)>1:
            self.history.pop()
            self.draw_step()

    def open_task(self):
        path = filedialog.askopenfilename(filetypes=[("调度任务", "*.json")])
        if path:
            try:
                task = json.loads(Path(path).read_text(encoding="utf-8-sig"))
                if task["format"] != "retro-dispatch-1":
                    raise ValueError("文件格式不匹配。")
                inputs(task["inputs"])
                for k, var in self.vars.items():
                    var.set(str(task["inputs"][k]))
                self.status.set(f"已打开 {Path(path).name}，请计算新方案。")
            except (ValueError, OSError, KeyError, TypeError) as exc:
                messagebox.showerror("无法打开任务", str(exc))

    def save_task(self):
        try:
            raw = self.raw()
            inputs(raw)
            data = json.dumps({"format":"retro-dispatch-1", "inputs":raw}, ensure_ascii=False, indent=2)
            self.save_file(data, ".json", "转运任务")
        except ValueError as exc:
            messagebox.showerror("参数无效", str(exc))

    def save_file(self, text, extension, name):
        path = filedialog.asksaveasfilename(defaultextension=extension, initialfile=name+extension,
                                            filetypes=[(name, "*"+extension)])
        if path:
            try:
                Path(path).write_text(text, encoding="utf-8-sig")
                self.status.set(f"已保存 {Path(path).name}")
            except OSError as exc:
                messagebox.showerror("无法保存", str(exc))

    def export(self):
        if self.plan:
            self.save_file(self.plan.report(), ".txt", "冷链转运调度单")


def main():
    root = tk.Tk()
    DispatchDesk(root)
    root.mainloop()


if __name__ == "__main__":
    main()
