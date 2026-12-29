# intent_router.py
import re
from typing import Dict, Tuple, Optional
from dataclasses import dataclass


@dataclass
class IntentResult:
    """意图解析结果"""
    intent_type: str  # "report_generation" 或 "free_query"
    topic: Optional[str]  # 专题类型：railing, waterproof, seismic
    project_name: Optional[str]  # 项目名称
    task: Optional[str]  # 任务类型：design_guide, report, calculation
    confidence: float  # 置信度


class IntentRouter:
    """意图路由器 - 解析用户自然语言，决定走哪个流程"""
    
    # 专题关键词映射
    TOPIC_KEYWORDS = {
        "railing": ["栏杆", "护栏", "扶手", "防护栏杆"],
        "waterproof": ["防水", "防潮", "屋面防水", "地下室防水"],
        "seismic": ["抗震", "地震", "设防烈度"],
        "fire": ["消防", "防火", "疏散"],
        "concrete": ["混凝土", "钢筋", "配筋"],
        "load": ["荷载", "承载力", "受力"]
    }
    
    # 任务关键词映射
    TASK_KEYWORDS = {
        "design_guide": ["设计指引", "设计指南", "设计要求", "设计规范"],
        "report": ["汇报", "报告", "总结", "专题"],
        "calculation": ["计算", "验算", "复核"],
        "validation": ["检查", "验证", "合规"]
    }
    
    # 项目名称提取模式
    PROJECT_PATTERNS = [
        r"([^，,。]+?)(?:项目|工程|建筑|学校|住宅|商业)",
        r"在做[一个]?([^，,。]+)",
        r"项目[名称]?[是为：]+([^，,。]+)"
    ]
    
    def parse(self, user_input: str) -> IntentResult:
        """解析用户输入，返回意图结果"""
        
        # 1. 判断是否为报告生成意图
        is_report_gen = self._is_report_generation_intent(user_input)
        
        if not is_report_gen:
            return IntentResult(
                intent_type="free_query",
                topic=None,
                project_name=None,
                task=None,
                confidence=0.8
            )
        
        # 2. 提取专题类型
        topic = self._extract_topic(user_input)
        
        # 3. 提取项目名称
        project_name = self._extract_project_name(user_input)
        
        # 4. 提取任务类型
        task = self._extract_task(user_input)
        
        # 5. 计算置信度
        confidence = self._calculate_confidence(user_input, topic, project_name)
        
        return IntentResult(
            intent_type="report_generation",
            topic=topic,
            project_name=project_name,
            task=task,
            confidence=confidence
        )
    
    def _is_report_generation_intent(self, text: str) -> bool:
        """判断是否为报告生成意图"""
        report_indicators = [
            "写一份", "生成", "制作", "输出",
            "设计指引", "专题汇报", "报告",
            "用专业工程规范的语言"
        ]
        return any(indicator in text for indicator in report_indicators)
    
    def _extract_topic(self, text: str) -> Optional[str]:
        """提取专题类型"""
        for topic, keywords in self.TOPIC_KEYWORDS.items():
            for keyword in keywords:
                if keyword in text:
                    return topic
        return None
    
    def _extract_project_name(self, text: str) -> Optional[str]:
        """提取项目名称"""
        for pattern in self.PROJECT_PATTERNS:
            match = re.search(pattern, text)
            if match:
                name = match.group(1).strip()
                if len(name) > 2 and len(name) < 50:
                    return name
        return None
    
    def _extract_task(self, text: str) -> str:
        """提取任务类型"""
        for task, keywords in self.TASK_KEYWORDS.items():
            for keyword in keywords:
                if keyword in text:
                    return task
        return "design_guide"  # 默认
    
    def _calculate_confidence(self, text: str, topic: Optional[str], project_name: Optional[str]) -> float:
        """计算置信度"""
        confidence = 0.5
        
        if topic:
            confidence += 0.3
        if project_name:
            confidence += 0.2
        if "设计指引" in text or "专题汇报" in text:
            confidence += 0.1
            
        return min(confidence, 1.0)