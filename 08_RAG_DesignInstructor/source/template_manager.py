# template_manager.py
import os
import yaml
from pathlib import Path
from typing import Dict, Any, List, Optional
from datetime import datetime
from jinja2 import Environment, FileSystemLoader, Template

from template_parser import TemplateParser
from models import TemplateSpec, ReportContext


class TemplateManager:
    """
    模板管理器 - 增强版
    
    新增功能：
    1. 模板解析（提取检索需求）
    2. 报告组装（将生成的章节填入模板）
    3. 热重载
    """
    
    def __init__(self, templates_dir: str = "./templates"):
        self.templates_dir = Path(templates_dir)
        self.templates_dir.mkdir(parents=True, exist_ok=True)
        
        # 初始化模板解析器
        self.parser = TemplateParser()
        
        # 初始化Jinja2环境（用于最终渲染）
        self.env = Environment(
            loader=FileSystemLoader(str(self.templates_dir)),
            autoescape=False,
            trim_blocks=True,
            lstrip_blocks=True
        )
        
        self._register_filters()
        
        # 缓存模板规格
        self.template_specs: Dict[str, TemplateSpec] = {}
        
        # 创建默认模板
        self._create_default_templates()
        
        print(f"✅ 模板管理器初始化完成")
        print(f"   模板目录: {self.templates_dir}")
    
    def _register_filters(self):
        """注册Jinja2过滤器"""
        self.env.filters['format_date'] = self._format_date
    
    def _format_date(self, date_str: str, fmt: str = "%Y-%m-%d") -> str:
        """日期格式化"""
        from datetime import datetime
        if isinstance(date_str, str):
            try:
                dt = datetime.fromisoformat(date_str)
                return dt.strftime(fmt)
            except:
                pass
        return datetime.now().strftime(fmt)
    
    def _create_default_templates(self):
        """创建默认模板（带检索标记）"""
        
        design_guideline_content = '''# {{ project_name }} - 设计指引报告

## 📋 基本信息

| 项目 | 内容 |
|------|------|
| **项目名称** | {{ project_name }} |
| **编制日期** | {{ date }} |
| **编制依据** | 国家现行设计规范 |

{{#chapter title="抗震设计要求" level=2 id="seismic"}}

{{#retrieve query="抗震设计基本要求" spec="GB50011" top_k=5}}

### 抗震设防类别

根据《建筑抗震设计规范》GB 50011-2010，本项目的抗震设防类别应根据建筑用途和规模确定。

### 地震作用计算

地震影响系数应根据设防烈度、场地类别、设计地震分组确定。

{{/chapter}}

{{#chapter title="混凝土结构要求" level=2 id="concrete"}}

{{#retrieve query="混凝土强度等级 配筋要求" spec="GB50010" top_k=5}}

### 材料要求

混凝土强度等级不应低于C20，当采用HRB400级钢筋时，屈服强度设计值fy=360N/mm²。

### 构造要求

纵向受力钢筋的最小配筋率应符合规范要求。

{{/chapter}}

{{#chapter title="荷载取值" level=2 id="load"}}

{{#retrieve query="荷载组合 分项系数" spec="GB50009" top_k=3}}

### 永久荷载

结构自重按实际尺寸计算。

### 可变荷载

楼面活荷载标准值根据使用功能确定。

{{/chapter}}

---
*报告生成时间: {{ timestamp }}*
'''
        
        # 确保目录存在并写入模板
        design_dir = self.templates_dir / "design_guideline"
        design_dir.mkdir(parents=True, exist_ok=True)
        
        main_template = design_dir / "main.md"
        if not main_template.exists():
            with open(main_template, 'w', encoding='utf-8') as f:
                f.write(design_guideline_content)
        
        # 创建配置文件
        config_file = design_dir / "config.yaml"
        if not config_file.exists():
            config = {
                "name": "设计指引报告",
                "description": "生成标准设计指引报告，包含抗震、混凝土、荷载等章节",
                "version": "1.0",
                "author": "RAG System"
            }
            with open(config_file, 'w', encoding='utf-8') as f:
                yaml.dump(config, f, allow_unicode=True)
    
    def load_template(self, template_name: str) -> Optional[TemplateSpec]:
        """加载并解析模板"""
        template_path = self.templates_dir / template_name / "main.md"
        
        if not template_path.exists():
            print(f"❌ 模板不存在: {template_path}")
            return None
        
        # 解析模板
        spec = self.parser.parse_template(template_path)
        self.template_specs[template_name] = spec
        
        print(f"   已加载模板: {template_name}")
        print(f"   章节数: {len(spec.chapters)}")
        
        return spec
    
    def list_templates(self) -> List[str]:
        """列出所有可用模板"""
        templates = []
        for item in self.templates_dir.iterdir():
            if item.is_dir() and (item / "main.md").exists():
                templates.append(item.name)
        return templates
    
    def get_template_info(self, template_name: str) -> Dict:
        """获取模板详细信息"""
        if template_name in self.template_specs:
            return self.parser.get_template_summary(self.template_specs[template_name])
        
        # 尝试加载
        spec = self.load_template(template_name)
        if spec:
            return self.parser.get_template_summary(spec)
        
        return {"error": f"模板 {template_name} 不存在"}
    
    def render_report(self, template_name: str, report_context: ReportContext) -> str:
        """
        渲染最终报告
        
        将生成的章节内容填入模板
        """
        template_path = self.templates_dir / template_name / "main.md"
        
        if not template_path.exists():
            return f"模板 {template_name} 不存在"
        
        with open(template_path, 'r', encoding='utf-8') as f:
            template_content = f.read()
        
        # 替换章节占位符为生成的内容
        for chapter_id, chapter_context in report_context.chapters.items():
            placeholder = f"{{{{{chapter_id}}}}}"
            template_content = template_content.replace(
                placeholder, 
                chapter_context.generated_content
            )
        
        # 移除所有剩余的检索标记（那些没有被章节覆盖的）
        import re
        template_content = re.sub(r'\{\{#retrieve[^}]*\}\}', '', template_content)
        template_content = re.sub(r'\{\{#chapter[^}]*\}\}', '', template_content)
        template_content = re.sub(r'\{\{/chapter\}\}', '', template_content)
        template_content = re.sub(r'\{\{RETRIEVE_RESULT\}\}', '', template_content)
        
        # 使用Jinja2渲染变量
        jinja_template = self.env.from_string(template_content)
        
        context = {
            "project_name": report_context.project_name,
            "date": datetime.now().strftime("%Y年%m月%d日"),
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "generated_at": report_context.generated_at,
            **report_context.metadata
        }
        
        try:
            return jinja_template.render(**context)
        except Exception as e:
            return f"渲染失败: {e}\n\n{template_content}"
    
    def reload(self):
        """热重载"""
        self.template_specs.clear()
        self.list_templates()
        print("✅ 模板已重新加载")