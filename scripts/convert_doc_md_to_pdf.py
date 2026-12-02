"""将源程序文档 markdown 转为 PDF，再提取前30+后30页"""
import os
import re
from docx import Document
from docx.shared import Pt, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx2pdf import convert
from pypdf import PdfReader, PdfWriter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MATERIAL_DIR = os.path.join(ROOT, "软著材料")
MD_PATH = os.path.join(MATERIAL_DIR, "源程序文档_完整版.md")

FONT_CN = "DengXian"
FONT_EN = "Times New Roman"
BODY_SIZE = Pt(9)
H1_SIZE = Pt(13)
H2_SIZE = Pt(12)
H3_SIZE = Pt(10)
CODE_SIZE = Pt(7.5)


def set_page(doc):
    for s in doc.sections:
        s.top_margin = Cm(1.5)
        s.bottom_margin = Cm(1.5)
        s.left_margin = Cm(1.5)
        s.right_margin = Cm(1.5)


def add_run(para, text, size=BODY_SIZE, bold=False):
    run = para.add_run(text)
    run.font.size = size
    run.font.bold = bold
    run.font.name = FONT_CN
    run._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)
    run._element.rPr.rFonts.set(qn("w:ascii"), FONT_EN)
    run._element.rPr.rFonts.set(qn("w:hAnsi"), FONT_EN)
    return run


def add_para(doc, text, size=BODY_SIZE, bold=False, center=False):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(1)
    p.paragraph_format.space_after = Pt(1)
    p.paragraph_format.line_spacing = 1.15
    if center:
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if text:
        add_run(p, text, size=size, bold=bold)
    return p


def add_code_line(doc, text):
    """单行代码 - 小号字体，无行距"""
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.0
    display = text[:160] if len(text) > 160 else (text or " ")
    add_run(p, display, size=CODE_SIZE)
    return p


def convert_md_to_docx():
    print("[1/3] 读取 markdown...")
    with open(MD_PATH, "r", encoding="utf-8") as f:
        lines = f.readlines()

    doc = Document()
    set_page(doc)

    in_code_block = False
    in_table = False
    line_count = 0

    for line in lines:
        stripped = line.rstrip("\n").rstrip("\r")
        line_count += 1

        if line_count % 500 == 0:
            print(f"  处理中... {line_count}/{len(lines)} 行")

        # Code block toggle
        if stripped.startswith("```"):
            in_code_block = not in_code_block
            continue

        # In code block
        if in_code_block:
            add_code_line(doc, stripped)
            continue

        # Table separator
        if stripped.startswith("|---") or stripped.startswith("| ---"):
            continue

        # Table row
        if stripped.startswith("|") and stripped.endswith("|"):
            add_para(doc, stripped, size=Pt(8))
            continue

        # Headings
        if stripped.startswith("# ") and not stripped.startswith("## "):
            add_para(doc, stripped[2:], size=H1_SIZE, bold=True)
        elif stripped.startswith("## ") and not stripped.startswith("### "):
            add_para(doc, stripped[3:], size=H2_SIZE, bold=True)
        elif stripped.startswith("### "):
            add_para(doc, stripped[4:], size=H3_SIZE, bold=True)
        elif stripped.startswith("#### "):
            add_para(doc, stripped[5:], size=Pt(10), bold=True)
        # Separator
        elif stripped.startswith("---"):
            add_para(doc, "─" * 80, size=Pt(6))
        # Empty line
        elif not stripped:
            add_para(doc, "", size=Pt(4))
        # Bold text
        elif stripped.startswith("**") and stripped.endswith("**"):
            add_para(doc, stripped[2:-2], bold=True)
        # List items
        elif stripped.startswith("- ") or stripped.startswith("* "):
            add_para(doc, "  • " + stripped[2:])
        elif re.match(r"^\d+\.\s", stripped):
            add_para(doc, stripped)
        # Normal text
        else:
            # Strip markdown bold/italic/links for cleaner docx
            clean = re.sub(r'\*\*(.+?)\*\*', r'\1', stripped)
            clean = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', clean)
            clean = re.sub(r'`([^`]+)`', r'\1', clean)
            add_para(doc, clean)

    docx_path = os.path.join(MATERIAL_DIR, "源程序文档_temp.docx")
    doc.save(docx_path)
    print(f"  docx 已保存: {docx_path}")
    return docx_path


def docx_to_pdf(docx_path):
    print("[2/3] docx → PDF (通过 Word 转换，请稍候)...")
    pdf_path = docx_path.replace(".docx", ".pdf")
    convert(docx_path, os.path.dirname(docx_path))
    if os.path.exists(pdf_path):
        size_mb = os.path.getsize(pdf_path) / 1024 / 1024
        print(f"  PDF 已生成: {pdf_path} ({size_mb:.1f} MB)")
        return pdf_path
    else:
        raise RuntimeError("PDF 转换失败")


def extract_pages(pdf_path):
    print("[3/3] 提取前30页 + 后30页...")
    reader = PdfReader(pdf_path)
    total = len(reader.pages)
    print(f"  总页数: {total}")

    writer = PdfWriter()

    # 前30页
    first_count = min(30, total)
    for i in range(first_count):
        writer.add_page(reader.pages[i])

    # 后30页
    last_start = max(first_count, total - 30)
    for i in range(last_start, total):
        writer.add_page(reader.pages[i])

    out_path = os.path.join(MATERIAL_DIR, "源程序文档_前30页+后30页.pdf")
    with open(out_path, "wb") as f:
        writer.write(f)

    size_mb = os.path.getsize(out_path) / 1024 / 1024
    print(f"  合并完成: {out_path}")
    print(f"  页数: {len(writer.pages)} (前{first_count} + 后{total - last_start})")
    print(f"  大小: {size_mb:.1f} MB")
    return out_path


def main():
    docx_path = convert_md_to_docx()
    pdf_path = docx_to_pdf(docx_path)
    out = extract_pages(pdf_path)

    # 清理临时文件
    os.remove(docx_path)
    if pdf_path != out:
        os.remove(pdf_path)
    print(f"\n=== 完成 ===\n{out}")


if __name__ == "__main__":
    main()
