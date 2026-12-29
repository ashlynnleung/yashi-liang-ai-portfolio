# skill_system.py
from abc import ABC, abstractmethod
from typing import Dict, Any, List
import re

from models import SkillContext


class BaseSkill(ABC):
    """Skill基类"""
    
    def __init__(self, name: str, description: str):
        self.name = name
        self.description = description
    
    @abstractmethod
    def can_handle(self, query: str) -> bool:
        pass
    
    @abstractmethod
    def execute(self, context: SkillContext, rag_system) -> Dict[str, Any]:
        pass


class TemplateReportSkill(BaseSkill):
    """模板报告生成Skill"""
    
    def __init__(self, template_manager):
        super().__init__(
            name="template_report",
            description="基于模板生成设计报告"
        )
        self.template_manager = template_manager
    
    def can_handle(self, query: str) -> bool:
        triggers = ["生成报告", "总结文档", "按模板", "设计报告"]
        return any(t in query for t in triggers)
    
    def execute(self, context: SkillContext, rag_system) -> Dict[str, Any]:
        # 这个Skill会在ReportGenerator中被调用
        return {
            "skill_name": self.name,
            "message": "报告生成功能已集成到主流程"
        }


class LibraryQuerySkill(BaseSkill):
    """知识库查询Skill"""
    
    def __init__(self):
        super().__init__(
            name="library_query",
            description="查询知识库信息"
        )
    
    def can_handle(self, query: str) -> bool:
        triggers = ["有哪些规范", "知识库", "规范列表", "已加载"]
        return any(t in query for t in triggers)
    
    def execute(self, context: SkillContext, rag_system) -> Dict[str, Any]:
        stats = rag_system.get_stats()
        return {
            "skill_name": self.name,
            "knowledge_base_info": stats
        }