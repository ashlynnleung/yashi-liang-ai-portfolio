# template_parser.py
import re
import yaml
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass

from models import ChapterSpec, RetrievalTask, TemplateSpec, RetrievalType


class TemplateParser:
    """
    模板解析器 - 解析模板中的检索标记，提取知识需求
    
    支持的标记语法：
    
    1. 基础检索标记：
       {{#retrieve query="抗震设计要求" top_k=5}}
    
    2. 指定规范编号：
       {{#retrieve query="混凝土强度" spec="GB50010" top_k=3}}
    
    3. 带ID的检索（用于依赖）：
       {{#retrieve id="anti_seismic" query="抗震设计" spec="GB50011"}}
    
    4. 章节定义：
       {{#chapter title="抗震设计" level=2}}
       ... 内容 ...
       {{/chapter}}
    
    5. 依赖声明：
       {{#depends on="anti_seismic"}}
    
    6. 计算标记：
       {{#calculate params="width=300,height=500"}}
    
    7. 验证标记：
       {{#validate}}
    """
    
    # 正则表达式模式
    PATTERN_RETRIEVE = r'\{\{#retrieve\s+([^}]+)\}\}'
    PATTERN_CHAPTER = r'\{\{#chapter\s+([^}]+)\}\}(.*?)\{\{/chapter\}\}'
    PATTERN_DEPENDS = r'\{\{#depends\s+on=["\']([^"\']+)["\']\}\}'
    PATTERN_CALCULATE = r'\{\{#calculate\s+([^}]+)\}\}'
    PATTERN_VALIDATE = r'\{\{#validate\}\}'
    
    def __init__(self):
        self.task_counter = 0
    
    def _next_task_id(self) -> str:
        """生成下一个任务ID"""
        self.task_counter += 1
        return f"task_{self.task_counter:03d}"
    
    def _parse_retrieve_params(self, params_str: str) -> Dict[str, Any]:
        """解析检索参数"""
        params = {}
        
        # 匹配 key="value" 或 key='value' 或 key=value
        patterns = [
            r'(\w+)=["\']([^"\']+)["\']',  # key="value"
            r'(\w+)=(\d+(?:\.\d+)?)',       # key=123
            r'(\w+)=(\w+)'                  # key=word
        ]
        
        for pattern in patterns:
            matches = re.findall(pattern, params_str)
            for key, value in matches:
                if value.isdigit():
                    params[key] = int(value)
                elif value.replace('.', '').isdigit():
                    params[key] = float(value)
                elif value in ['true', 'True']:
                    params[key] = True
                elif value in ['false', 'False']:
                    params[key] = False
                else:
                    params[key] = value
        
        return params
    
    def _parse_retrieve_tag(self, tag_content: str, chapter_id: str) -> RetrievalTask:
        """解析检索标记，生成检索任务"""
        params = self._parse_retrieve_params(tag_content)
        
        task_id = params.get('id', self._next_task_id())
        query = params.get('query', '')
        spec_code = params.get('spec', None)
        topic = params.get('topic', 'general')
        top_k = params.get('top_k', 5)
        
        # 确定检索类型
        ret_type = RetrievalType.HYBRID
        if spec_code:
            ret_type = RetrievalType.SPEC_CODE
        elif params.get('type') == 'keyword':
            ret_type = RetrievalType.KEYWORD
        elif params.get('type') == 'semantic':
            ret_type = RetrievalType.SEMANTIC
        
        return RetrievalTask(
            task_id=task_id,
            chapter_id=chapter_id,
            query=query,
            spec_code=spec_code,
            topic=topic,
            top_k=top_k,
            retrieval_type=ret_type,
            priority=params.get('priority', 5),
            depends_on=[]
        )
    
    def _parse_chapter(self, match: re.Match, template_content: str) -> Tuple[ChapterSpec, str]:
        """解析章节定义"""
        params_str = match.group(1)
        chapter_content = match.group(2)
        
        # 解析章节参数
        params = self._parse_retrieve_params(params_str)
        chapter_id = params.get('id', f"chap_{self.task_counter}")
        title = params.get('title', '未命名章节')
        level = params.get('level', 2)
        
        # 解析章节内的检索任务
        retrieval_tasks = []
        
        # 查找所有检索标记
        for ret_match in re.finditer(self.PATTERN_RETRIEVE, chapter_content):
            task = self._parse_retrieve_tag(ret_match.group(1), chapter_id)
            retrieval_tasks.append(task)
        
        # 检查是否需要计算
        requires_calculation = bool(re.search(self.PATTERN_CALCULATE, chapter_content))
        
        # 检查是否需要验证
        requires_validation = bool(re.search(self.PATTERN_VALIDATE, chapter_content))
        
        # 移除标记后的纯净内容（保留占位符）
        clean_content = chapter_content
        clean_content = re.sub(self.PATTERN_RETRIEVE, '{{RETRIEVE_RESULT}}', clean_content)
        clean_content = re.sub(self.PATTERN_CALCULATE, '{{CALCULATION_RESULT}}', clean_content)
        clean_content = re.sub(self.PATTERN_VALIDATE, '{{VALIDATION_RESULT}}', clean_content)
        
        chapter = ChapterSpec(
            chapter_id=chapter_id,
            title=title,
            level=level,
            content_before="",  # 会在后续处理
            retrieval_tasks=retrieval_tasks,
            template_after=clean_content,
            requires_calculation=requires_calculation,
            requires_validation=requires_validation
        )
        
        return chapter, clean_content
    
    def parse_template(self, template_path: Path) -> TemplateSpec:
        """解析模板文件"""
        with open(template_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # 解析所有章节
        chapters = []
        remaining_content = content
        
        for match in re.finditer(self.PATTERN_CHAPTER, content, re.DOTALL):
            chapter, chapter_clean = self._parse_chapter(match, content)
            chapters.append(chapter)
            # 移除已解析的章节
            remaining_content = remaining_content.replace(match.group(0), f'{{{{{chapter.chapter_id}}}}}')
        
        # 解析全局检索任务（不在任何章节内的检索标记）
        global_tasks = []
        for ret_match in re.finditer(self.PATTERN_RETRIEVE, remaining_content):
            task = self._parse_retrieve_tag(ret_match.group(1), "global")
            global_tasks.append(task)
        
        # 处理依赖关系
        self._resolve_dependencies(chapters, global_tasks, content)
        
        # 提取模板名称
        template_name = template_path.stem
        
        # 尝试读取配置
        config_path = template_path.parent / "config.yaml"
        description = ""
        if config_path.exists():
            with open(config_path, 'r', encoding='utf-8') as f:
                config = yaml.safe_load(f)
                description = config.get('description', '')
        
        return TemplateSpec(
            template_name=template_name,
            description=description,
            chapters=chapters,
            global_retrieval_tasks=global_tasks
        )
    
    def _resolve_dependencies(self, chapters: List[ChapterSpec], 
                               global_tasks: List[RetrievalTask],
                               content: str):
        """解析任务间的依赖关系"""
        # 查找依赖标记
        for dep_match in re.finditer(self.PATTERN_DEPENDS, content):
            depends_on = dep_match.group(1)
            
            # 找到依赖所在的任务
            for task in global_tasks:
                if task.task_id == depends_on:
                    # 这里简化处理，实际需要更精细的依赖追踪
                    pass
    
    def get_template_summary(self, template_spec: TemplateSpec) -> Dict:
        """获取模板摘要信息"""
        total_tasks = len(template_spec.global_retrieval_tasks)
        tasks_by_chapter = {}
        
        for chapter in template_spec.chapters:
            tasks_by_chapter[chapter.chapter_id] = len(chapter.retrieval_tasks)
            total_tasks += len(chapter.retrieval_tasks)
        
        return {
            "template_name": template_spec.template_name,
            "description": template_spec.description,
            "chapter_count": len(template_spec.chapters),
            "total_retrieval_tasks": total_tasks,
            "tasks_by_chapter": tasks_by_chapter,
            "chapters": [
                {
                    "id": c.chapter_id,
                    "title": c.title,
                    "level": c.level,
                    "task_count": len(c.retrieval_tasks)
                }
                for c in template_spec.chapters
            ]
        }