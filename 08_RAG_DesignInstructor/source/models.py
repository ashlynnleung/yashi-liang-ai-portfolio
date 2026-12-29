# models.py
from dataclasses import dataclass, field
from typing import Dict, Any, List, Tuple, Optional
from datetime import datetime
import hashlib
from enum import Enum
import uuid


class RetrievalType(Enum):
    """检索类型"""
    KEYWORD = "keyword"      # 关键词检索
    SEMANTIC = "semantic"    # 语义检索
    HYBRID = "hybrid"        # 混合检索
    SPEC_CODE = "spec_code"  # 规范编号精确检索


@dataclass
class RetrievalTask:
    """检索任务"""
    task_id: str
    chapter_id: str
    query: str                    # 检索查询词
    spec_code: Optional[str]      # 指定规范编号（如GB50010）
    topic: str                    # 主题分类
    top_k: int = 5
    retrieval_type: RetrievalType = RetrievalType.HYBRID
    priority: int = 5             # 优先级 1-10，数字越小越高
    depends_on: List[str] = field(default_factory=list)  # 依赖的任务ID


@dataclass
class RetrievalResult:
    """检索结果"""
    task_id: str
    success: bool
    chunks: List[Tuple[str, Dict, float]]  # (content, metadata, score)
    error: Optional[str] = None
    elapsed_time: float = 0.0


@dataclass
class ChapterSpec:
    """章节规格"""
    chapter_id: str
    title: str
    level: int                    # 标题级别（1-6）
    content_before: str           # 模板中章节前的固定内容
    retrieval_tasks: List[RetrievalTask]  # 该章节需要的检索任务
    template_after: str           # 检索结果插入位置的模板
    requires_calculation: bool = False
    requires_validation: bool = False


@dataclass
class TemplateSpec:
    """模板规格"""
    template_name: str
    description: str
    chapters: List[ChapterSpec]
    global_retrieval_tasks: List[RetrievalTask] = field(default_factory=list)

@dataclass
class DocumentChunk:
    """文档切片数据结构"""
    content: str
    metadata: Dict[str, Any]
    chunk_id: str = ""
    
    def __post_init__(self):
        if not self.chunk_id:
            # 使用多种信息确保唯一性
            source = self.metadata.get('source', 'unknown')
            chunk_index = self.metadata.get('chunk_index', 0)
            # 加入随机UUID确保绝对唯一
            unique_str = f"{source}_{chunk_index}_{uuid.uuid4().hex}"
            self.chunk_id = hashlib.md5(unique_str.encode('utf-8')).hexdigest()


@dataclass
class ChapterContext:
    """章节上下文（独立）"""
    chapter_id: str
    chapter_title: str
    retrieval_results: List[RetrievalResult]
    generated_content: str = ""
    calculation_result: Optional[str] = None
    validation_result: Optional[Dict] = None


@dataclass
class ReportContext:
    """报告上下文（聚合所有章节）"""
    template_name: str
    project_name: str
    generated_at: str
    chapters: Dict[str, ChapterContext]
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class QueryResult:
    """查询结果"""
    question: str
    keywords: List[str]
    design_guideline: str
    retrieved_chunks: List[Tuple[str, Dict, float]]
    skill_triggered: bool = False
    skill_result: Optional[Dict] = None
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())


@dataclass
class KnowledgeBaseInfo:
    """知识库信息"""
    name: str
    path: str
    doc_count: int
    chunk_count: int
    last_updated: str
    file_types: List[str]