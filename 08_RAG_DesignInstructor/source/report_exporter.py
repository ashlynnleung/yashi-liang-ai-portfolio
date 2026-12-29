# report_exporter.py
import os
import re
from pathlib import Path
from typing import Optional
from datetime import datetime

# 可选依赖（用户按需安装）
try:
    from markdown import markdown
    MARKDOWN_AVAILABLE = True
except ImportError:
    MARKDOWN_AVAILABLE = False

try:
    from docx import Document
    from docx.shared import Inches, Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    DOCX_AVAILABLE = True
except ImportError:
    DOCX_AVAILABLE = False

try:
    from pptx import Presentation
    from pptx.util import Inches as PptxInches
    from pptx.enum.text import PP_ALIGN
    PPTX_AVAILABLE = True
except ImportError:
    PPTX_AVAILABLE = False


class ReportExporter:
    """报告导出器 - 支持 Markdown/Word/PPTX 格式"""
    
    def __init__(self, output_dir: str = "./reports"):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        
        # 检查可用格式
        self.available_formats = ["md"]
        if DOCX_AVAILABLE:
            self.available_formats.append("docx")
        if PPTX_AVAILABLE:
            self.available_formats.append("pptx")
        
        print(f"✅ 报告导出器初始化完成")
        print(f"   可用格式: {self.available_formats}")
    
    def export(self, markdown_content: str, report_name: str, formats: list = None) -> dict:
        """
        导出报告到指定格式
        
        参数：
        - markdown_content: Markdown 格式的报告内容
        - report_name: 报告名称（不含扩展名）
        - formats: 输出格式列表，如 ["docx", "pptx"]，默认 ["md", "docx"]
        
        返回：{format: file_path}
        """
        if formats is None:
            formats = ["md", "docx"] if DOCX_AVAILABLE else ["md"]
        
        results = {}
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base_name = f"{report_name}_{timestamp}"
        
        # 1. 保存 Markdown 源文件（始终保存）
        md_path = self.output_dir / f"{base_name}.md"
        with open(md_path, 'w', encoding='utf-8') as f:
            f.write(markdown_content)
        results["md"] = str(md_path)
        
        # 2. 导出 Word
        if "docx" in formats and DOCX_AVAILABLE:
            docx_path = self.output_dir / f"{base_name}.docx"
            self._markdown_to_docx(markdown_content, docx_path)
            results["docx"] = str(docx_path)
        
        # 3. 导出 PPTX
        if "pptx" in formats and PPTX_AVAILABLE:
            pptx_path = self.output_dir / f"{base_name}.pptx"
            self._markdown_to_pptx(markdown_content, pptx_path)
            results["pptx"] = str(pptx_path)
        
        return results
    
    def _markdown_to_docx(self, md_content: str, output_path: Path):
        """将 Markdown 转换为 Word 文档"""
        doc = Document()
        
        # 设置默认字体
        style = doc.styles['Normal']
        style.font.name = '宋体'
        style.font.size = Pt(12)
        
        lines = md_content.split('\n')
        i = 0
        
        while i < len(lines):
            line = lines[i].strip()
            
            if not line:
                i += 1
                continue
            
            # 处理标题
            if line.startswith('# '):
                # 一级标题
                heading = doc.add_heading(line[2:], level=1)
                heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
                
            elif line.startswith('## '):
                # 二级标题
                doc.add_heading(line[3:], level=2)
                
            elif line.startswith('### '):
                # 三级标题
                doc.add_heading(line[4:], level=3)
                
            elif line.startswith('|'):
                # 表格处理
                table_lines = []
                while i < len(lines) and lines[i].strip().startswith('|'):
                    table_lines.append(lines[i].strip())
                    i += 1
                i -= 1  # 回退一步
                self._add_table_to_docx(doc, table_lines)
                
            elif line.startswith('- ') or line.startswith('* '):
                # 列表项
                doc.add_paragraph(line[2:], style='List Bullet')
                
            elif line.startswith('> '):
                # 引用块
                p = doc.add_paragraph(line[2:])
                p.paragraph_format.left_indent = Inches(0.5)
                p.runs[0].italic = True
                
            elif line.startswith('```'):
                # 代码块（作为等宽字体处理）
                code_lines = []
                i += 1
                while i < len(lines) and not lines[i].strip().startswith('```'):
                    code_lines.append(lines[i])
                    i += 1
                code_text = '\n'.join(code_lines)
                p = doc.add_paragraph(code_text)
                p.runs[0].font.name = 'Consolas'
                p.runs[0].font.size = Pt(10)
                
            elif line.startswith('---'):
                # 分隔线
                doc.add_paragraph('_' * 50)
                
            else:
                # 普通段落
                p = doc.add_paragraph(line)
                p.paragraph_format.first_line_indent = Inches(0.2)
            
            i += 1
        
        doc.save(str(output_path))
    
    def _add_table_to_docx(self, doc, table_lines: list):
        """将 Markdown 表格添加到 Word 文档"""
        # 解析表格
        rows = []
        for line in table_lines:
            if line.startswith('|') and line.endswith('|'):
                cells = [c.strip() for c in line[1:-1].split('|')]
                # 跳过分隔行（包含 --- 的行）
                if not any('---' in cell for cell in cells):
                    rows.append(cells)
        
        if not rows:
            return
        
        # 创建表格
        table = doc.add_table(rows=len(rows), cols=len(rows[0]))
        table.style = 'Light Grid Accent 1'
        
        # 填充数据
        for i, row_cells in enumerate(rows):
            for j, cell_text in enumerate(row_cells):
                table.cell(i, j).text = cell_text
                # 表头加粗
                if i == 0:
                    table.cell(i, j).paragraphs[0].runs[0].bold = True
    
    def _markdown_to_pptx(self, md_content: str, output_path: Path):
        """将 Markdown 转换为 PPTX 演示文稿"""
        prs = Presentation()
        
        # 设置幻灯片尺寸为16:9
        prs.slide_width = PptxInches(10)
        prs.slide_height = PptxInches(5.625)
        
        lines = md_content.split('\n')
        
        # 按章节分页
        current_slide = None
        current_content = []
        slide_title = "设计指引报告"
        
        for line in lines:
            line = line.strip()
            
            # 一级标题 = 新幻灯片
            if line.startswith('# '):
                # 保存上一张幻灯片
                if current_slide is not None:
                    self._add_content_to_pptx_slide(prs, slide_title, current_content)
                
                # 开始新幻灯片
                slide_title = line[2:]
                current_content = []
                
            elif line.startswith('## '):
                # 二级标题 = 幻灯片内的小标题
                current_content.append(('heading', line[3:]))
                
            elif line.startswith('|'):
                # 表格
                current_content.append(('table', line))
                
            elif line.startswith('- ') or line.startswith('* '):
                # 列表项
                current_content.append(('bullet', line[2:]))
                
            elif line.startswith('---'):
                # 分隔线，忽略
                pass
                
            elif line and not line.startswith('#'):
                # 普通段落
                current_content.append(('paragraph', line))
        
        # 保存最后一张幻灯片
        if current_slide is not None or current_content:
            self._add_content_to_pptx_slide(prs, slide_title, current_content)
        
        # 至少有一张幻灯片
        if len(prs.slides) == 0:
            slide_layout = prs.slide_layouts[1]
            slide = prs.slides.add_slide(slide_layout)
            title = slide.shapes.title
            title.text = "设计指引报告"
        
        prs.save(str(output_path))
    
    def _add_content_to_pptx_slide(self, prs, title: str, contents: list):
        """向 PPTX 幻灯片添加内容"""
        # 使用标题+内容布局
        slide_layout = prs.slide_layouts[1]
        slide = prs.slides.add_slide(slide_layout)
        
        # 设置标题
        if slide.shapes.title:
            slide.shapes.title.text = title[:50]  # 标题长度限制
        
        # 获取内容占位符
        body_shape = slide.placeholders[1] if len(slide.placeholders) > 1 else None
        
        if body_shape:
            text_frame = body_shape.text_frame
            text_frame.clear()
            
            for content_type, content in contents:
                if content_type == 'heading':
                    p = text_frame.add_paragraph()
                    p.text = content
                    p.font.bold = True
                    p.font.size = Pt(18)
                    p.space_before = Pt(12)
                    
                elif content_type == 'bullet':
                    p = text_frame.add_paragraph()
                    p.text = content
                    p.level = 0
                    p.font.size = Pt(14)
                    
                elif content_type == 'paragraph':
                    p = text_frame.add_paragraph()
                    p.text = content
                    p.font.size = Pt(12)
                    
                elif content_type == 'table':
                    # 表格简化处理（PPTX中表格较复杂，先添加提示）
                    p = text_frame.add_paragraph()
                    p.text = "[表格内容详见Word版本]"
                    p.font.italic = True
                    p.font.size = Pt(10)