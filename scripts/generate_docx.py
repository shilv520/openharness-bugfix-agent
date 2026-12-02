"""Convert 软著材料 txt files to properly formatted .docx files"""
import os
from docx import Document
from docx.shared import Pt, Cm, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT, "软著材料")

SOFTWARE_NAME = "OpenHarness BugFix Agent"
VERSION = "V3.0"
LINES_PER_PAGE = 50

def set_page_margins(doc, top=2.0, bottom=2.0, left=2.5, right=2.0):
    """Set page margins in cm"""
    for section in doc.sections:
        section.top_margin = Cm(top)
        section.bottom_margin = Cm(bottom)
        section.left_margin = Cm(left)
        section.right_margin = Cm(right)

def add_header_line(doc, text):
    """Add a page header line (software name + version + page info)"""
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.0
    run = p.add_run(text)
    run.font.size = Pt(9)
    run.font.name = "宋体"
    run._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
    return p

def add_code_line(doc, text):
    """Add a line of source code"""
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.0
    run = p.add_run(text if text else " ")
    run.font.size = Pt(8)
    run.font.name = "Courier New"
    return p

def add_separator(doc):
    """Add a separator line"""
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.0
    run = p.add_run("-" * 75)
    run.font.size = Pt(8)
    run.font.name = "Courier New"

def convert_source_file(input_name, output_name):
    """Convert source code txt to formatted docx"""
    input_path = os.path.join(SRC_DIR, input_name)
    if not os.path.exists(input_path):
        print(f"  [SKIP] {input_name} not found")
        return

    with open(input_path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    doc = Document()
    set_page_margins(doc, top=1.5, bottom=1.5, left=1.5, right=1.5)

    for line in lines:
        stripped = line.rstrip("\n").rstrip("\r")
        # Detect header lines
        if stripped.startswith(f"{SOFTWARE_NAME}") and "页" in stripped:
            add_header_line(doc, stripped)
        elif stripped.startswith("-" * 60) and len(stripped) > 50:
            add_separator(doc)
        elif stripped == "":
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.0
            run = p.add_run(" ")
            run.font.size = Pt(8)
        else:
            # Truncate very long lines to fit A4 width
            display = stripped[:120]
            add_code_line(doc, display)

    output_path = os.path.join(SRC_DIR, output_name)
    doc.save(output_path)
    print(f"  [OK] {output_name}")

def convert_manual():
    """Convert 软件操作手册 to a properly formatted docx"""
    input_path = os.path.join(SRC_DIR, "软件操作手册.txt")
    if not os.path.exists(input_path):
        print("  [SKIP] 软件操作手册.txt not found")
        return

    with open(input_path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    doc = Document()
    set_page_margins(doc, top=2.0, bottom=2.0, left=2.5, right=2.0)

    for line in lines:
        stripped = line.rstrip("\n").rstrip("\r")

        # Page headers
        if stripped.startswith(f"{SOFTWARE_NAME}") and "页" in stripped:
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.0
            run = p.add_run(stripped)
            run.font.size = Pt(9)
            run.font.name = "宋体"
            run._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
            continue

        # Separator
        if stripped.startswith("-" * 60):
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.0
            run = p.add_run("-" * 75)
            run.font.size = Pt(8)
            continue

        # Chapter titles (centered)
        is_title = False
        for prefix in ["第", "附", "一、", "二、", "三、", "四、", "五、", "六、", "七、", "八、", "九、", "十"]:
            if stripped.startswith(prefix) and ("章" in stripped or "录" in stripped or "、" in stripped):
                is_title = True
                break

        # Section headers (bold)
        is_section = any(stripped.startswith(f"{i}.{j}") for i in range(1, 11) for j in range(1, 11))

        if is_title:
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(12)
            p.paragraph_format.space_after = Pt(6)
            run = p.add_run(stripped)
            run.font.size = Pt(14)
            run.font.bold = True
            run.font.name = "宋体"
            run._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
        elif is_section:
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.space_after = Pt(3)
            run = p.add_run(stripped)
            run.font.size = Pt(11)
            run.font.bold = True
            run.font.name = "宋体"
            run._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
        elif stripped == "":
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            run = p.add_run(" ")
            run.font.size = Pt(10)
        else:
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.3
            run = p.add_run(stripped)
            run.font.size = Pt(10)
            run.font.name = "宋体"
            run._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")

    output_path = os.path.join(SRC_DIR, "软件操作手册.docx")
    doc.save(output_path)
    print(f"  [OK] 软件操作手册.docx")


def main():
    print("Generating .docx files...\n")

    # Source code files
    print("[源程序]")
    convert_source_file("源程序_前30页.txt", "源程序_前30页.docx")
    convert_source_file("源程序_后30页.txt", "源程序_后30页.docx")

    # Documentation files
    print("[文档]")
    convert_source_file("文档_前30页.txt", "文档_前30页.docx")
    convert_source_file("文档_后30页.txt", "文档_后30页.docx")

    # Manual
    print("[操作手册]")
    convert_manual()

    print(f"\nAll .docx files in: {SRC_DIR}")
    print("Done! You can now open them in Word and Save As PDF.")


if __name__ == "__main__":
    main()
