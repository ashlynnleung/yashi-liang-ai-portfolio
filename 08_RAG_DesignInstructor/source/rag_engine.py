# rag_engine.py
import os
import re
import json
from pathlib import Path
from typing import List, Dict, Tuple, Optional, Any
from datetime import datetime
import pypdf
from docx import Document as DocxDocument
from pptx import Presentation
from sentence_transformers import SentenceTransformer
import chromadb
from chromadb.config import Settings
from rank_bm25 import BM25Okapi
import requests
import jieba
import jieba.posseg as pseg
import cryptography

from models import DocumentChunk

import pdf2image
import pytesseract


class OllamaRAG:
    """RAG核心引擎 - 负责文档加载、检索、生成"""
    
    def __init__(
        self,
        embedding_model: str = "BAAI/bge-large-zh-v1.5",
        ollama_model: str = "qwen2.5:7b",
        ollama_host: str = "http://localhost:11434",
        chroma_path: str = "./chroma_db",
        library_dir: str = "./library",
        report_output_dir: str = "./reports"
    ):
        print("\n" + "="*60)
        print("🚀 初始化RAG核心引擎")
        print("="*60)
        
        self.ollama_host = ollama_host
        self.ollama_model = ollama_model
        self.library_dir = Path(library_dir)
        self.report_output_dir = report_output_dir
        
        os.makedirs(report_output_dir, exist_ok=True)
        self.library_dir.mkdir(parents=True, exist_ok=True)
        
        # 初始化Embedding模型
        print(f"\n📚 加载Embedding模型: {embedding_model}")
        self.embedding_model = SentenceTransformer(embedding_model)
        
        # 向量数据库
        self._init_vector_store(chroma_path)
        
        # BM25
        self.bm25_corpus = []
        self.bm25_chunk_ids = []
        self.bm25_index = None
        
        # 停用词
        self.stopwords = self._get_stopwords()
        
        # 存储
        self.all_chunks: Dict[str, DocumentChunk] = {}
        self.loaded_files: List[str] = []

        # 加载已有向量数据库后，重建 BM25 索引
        if self.collection.count() > 0:
            print(f"   🔄 重建 BM25 索引...")
            self._rebuild_bm25_index()
            print(f"   ✅ BM25 索引重建完成，{len(self.bm25_corpus)} 个切片")
        
        print(f"✅ RAG引擎初始化完成")


    def _rebuild_bm25_index(self):
        """从已有向量数据库重建 BM25 索引"""
        all_data = self.collection.get()
        
        if not all_data['documents']:
            return
        
        # 重建 BM25 索引
        self.bm25_corpus = []
        self.bm25_chunk_ids = []
        
        for i, doc in enumerate(all_data['documents']):
            chunk_id = all_data['ids'][i]
            tokenized = self._tokenize(doc)
            if tokenized:
                self.bm25_corpus.append(tokenized)
                self.bm25_chunk_ids.append(chunk_id)
        
        if self.bm25_corpus:
            from rank_bm25 import BM25Okapi
            self.bm25_index = BM25Okapi(self.bm25_corpus)
            
            # 同时重建 all_chunks
            for i, doc in enumerate(all_data['documents']):
                chunk_id = all_data['ids'][i]
                self.all_chunks[chunk_id] = DocumentChunk(
                    content=doc,
                    metadata=all_data['metadatas'][i] or {}
                )
        
            self.loaded_files = list(set(
                m.get('source') for m in all_data['metadatas'] if m and 'source' in m
            ))

    def _init_vector_store(self, chroma_path: str):
        """初始化向量存储"""
        self.chroma_client = chromadb.PersistentClient(
            path=chroma_path,
            settings=Settings(anonymized_telemetry=False)
        )
        self.collection_name = "design_specs"
        
        # 检查 collection 是否已存在
        existing_collections = [c.name for c in self.chroma_client.list_collections()]
        
        if self.collection_name in existing_collections:
            # 已存在，直接获取
            self.collection = self.chroma_client.get_collection(self.collection_name)
            print(f"   ✅ 使用已有向量数据库，包含 {self.collection.count()} 个切片")
        else:
            # 不存在，创建新的
            self.collection = self.chroma_client.create_collection(
                name=self.collection_name,
                metadata={"hnsw:space": "cosine"}
            )
            print(f"   ✅ 创建新的向量数据库")
    
    def _get_stopwords(self) -> set:
        """停用词表"""
        return {
            '的', '了', '是', '在', '我', '有', '和', '就', '不', '人', '都', '一', '一个',
            '上', '也', '很', '到', '说', '要', '去', '你', '会', '着', '没有', '看', '好',
            '这', '那', '什么', '他', '她', '它', '我们', '你们', '他们', '自己', '这个',
            '那个', '这些', '那些', '这样', '那样', '这里', '那里', '怎么', '什么', '为什么',
            '可以', '应该', '需要', '进行', '使用', '采用', '根据', '按照', '以及', '或者'
        }
    
    # ============== 文档加载 ==============
    def load_document(self, file_path: str) -> List[DocumentChunk]:
        """加载文档 - 纯 CPU 方案"""
        if os.path.isdir(file_path):
            return self._load_directory(file_path)
        
        print(f"📄 加载文档: {file_path}")
        
        # 检查文件类型
        supported_ext = ['.pdf', '.docx', '.pptx', '.txt', '.md']
        if not any(file_path.lower().endswith(ext) for ext in supported_ext):
            print(f"   ⚠️ 不支持的文件类型: {file_path}")
            return []
        
        try:
            # 根据扩展名选择解析器
            if file_path.endswith('.pdf'):
                full_text = self._parse_pdf(file_path)
            elif file_path.endswith('.docx'):
                full_text = self._parse_docx(file_path)
            elif file_path.endswith('.pptx'):
                full_text = self._parse_pptx(file_path)
            elif file_path.endswith('.txt') or file_path.endswith('.md'):
                with open(file_path, 'r', encoding='utf-8') as f:
                    full_text = f.read()
            else:
                print(f"   ⚠️ 不支持的文件类型: {file_path}")
                return []
            
            if not full_text or len(full_text.strip()) < 10:
                print(f"   ⚠️ 文档内容为空或过短")
                return []
            
            chunks = self._smart_chunking(full_text, file_path)
            self._add_to_vector_store(chunks)
            self._update_bm25_index(chunks)
            
            for chunk in chunks:
                self.all_chunks[chunk.chunk_id] = chunk
            
            self.loaded_files.append(file_path)
            print(f"   ✅ 加载完成，{len(chunks)} 个切片")
            return chunks
            
        except Exception as e:
            print(f"   ❌ 加载失败: {e}")
            return []
    
    def _parse_pdf(self, file_path: str) -> str:
        
        # ========== 方法2：OCR 识别 ==========
        try:
            images = pdf2image.convert_from_path(file_path, dpi=150)
            ocr_text = ""
            for i, img in enumerate(images):
                page_text = pytesseract.image_to_string(img, lang='chi_sim+eng')
                if page_text.strip():
                    ocr_text += f"--- 第{i+1}页 ---\n{page_text}\n"
            
            if ocr_text.strip():
                print(f"   ✅ OCR 提取成功，共 {len(images)} 页，{len(ocr_text)} 字符")
                return ocr_text
            else:
                print(f"   ⚠️ OCR 未提取到文字")
                return ""
                
        except Exception as e:
            print(f"   ❌ OCR 失败: {e}")
            return ""
    
    def _parse_docx(self, file_path: str) -> str:
        """解析 DOCX 文件"""
        try:
            doc = DocxDocument(file_path)
            text = "\n".join([para.text for para in doc.paragraphs])
            return text
        except Exception as e:
            print(f"   ❌ DOCX 解析失败: {e}")
            return ""
    
    def _parse_pptx(self, file_path: str) -> str:
        """解析 PPTX 文件"""
        try:
            prs = Presentation(file_path)
            text = ""
            for slide in prs.slides:
                for shape in slide.shapes:
                    if hasattr(shape, "text") and shape.text:
                        text += shape.text + "\n"
            return text
        except Exception as e:
            print(f"   ❌ PPTX 解析失败: {e}")
            return ""
        
    def _load_directory(self, dir_path: str) -> List[DocumentChunk]:
        """批量加载目录"""
        print(f"📁 批量加载目录: {dir_path}")
        all_chunks = []
        
        for ext in ['*.pdf', '*.docx', '*.pptx', '*.txt', '*.md']:
            for file_path in Path(dir_path).glob(ext):
                chunks = self.load_document(str(file_path))
                all_chunks.extend(chunks)
        
        print(f"   ✅ 目录加载完成，共 {len(all_chunks)} 个切片")
        return all_chunks

      
    def load_library(self):
        """加载library目录下的所有规范文档"""
        print("\n📚 加载规范知识库...")
        result = self.load_document(str(self.library_dir))
        
        # 验证保存是否成功
        print(f"\n   💾 加载完成，Collection 中共有 {self.collection.count()} 个切片")
        
        return result

    
    def _smart_chunking(self, text: str, source: str, chunk_size: int = 500, overlap: int = 50) -> List[DocumentChunk]:
        """智能切片"""
        chunks = []
        lines = text.split('\n')
        
        current_chunk = []
        current_length = 0
        
        for line in lines:
            line = line.strip()
            if not line:
                continue
            
            if current_length + len(line) > chunk_size and current_chunk:
                chunk_text = '\n'.join(current_chunk)
                if chunk_text:
                    chunks.append(DocumentChunk(
                        content=chunk_text,
                        metadata={"source": os.path.basename(source), "source_path": source}
                    ))
                
                overlap_lines = current_chunk[-min(overlap//50, len(current_chunk)):]
                current_chunk = overlap_lines
                current_length = sum(len(l) for l in overlap_lines)
            
            current_chunk.append(line)
            current_length += len(line)
        
        if current_chunk:
            chunk_text = '\n'.join(current_chunk)
            if chunk_text:
                chunks.append(DocumentChunk(
                    content=chunk_text,
                    metadata={"source": os.path.basename(source), "source_path": source}
                ))
        
        return chunks
    
    def _add_to_vector_store(self, chunks: List[DocumentChunk]):
        """添加到向量库"""
        if not chunks:
            return
        
        texts = [c.content for c in chunks]
        metadatas = [c.metadata for c in chunks]
        ids = [c.chunk_id for c in chunks]
        embeddings = self.embedding_model.encode(texts).tolist()
        
        self.collection.add(
            embeddings=embeddings,
            documents=texts,
            metadatas=metadatas,
            ids=ids
        )

        # 强制刷新到磁盘
        try:
            self.collection.count()  # 触发 flush
        except:
            pass
    
    def _update_bm25_index(self, chunks: List[DocumentChunk]):
        """更新BM25索引"""
        tokenized = [self._tokenize(c.content) for c in chunks]
        
        if self.bm25_index is None:
            self.bm25_corpus = tokenized
            self.bm25_chunk_ids = [c.chunk_id for c in chunks]
        else:
            self.bm25_corpus.extend(tokenized)
            self.bm25_chunk_ids.extend([c.chunk_id for c in chunks])
        
        self.bm25_index = BM25Okapi(self.bm25_corpus)
    
    def _tokenize(self, text: str) -> List[str]:
        """分词"""
        tokens = jieba.lcut(text)
        return [t for t in tokens if t not in self.stopwords and len(t) > 1]
    
    # ============== 检索方法 ==============
    
    def extract_keywords(self, query: str) -> List[str]:
        """提取关键词"""
        words = pseg.cut(query)
        keep_tags = {'n', 'v', 'a', 'nr', 'ns', 'nt', 'vn', 'an', 'eng'}
        keywords = []
        
        for word, flag in words:
            if len(word) >= 2 and flag in keep_tags:
                keywords.append(word)
        
        return list(dict.fromkeys(keywords))[:10]
    
    def hybrid_search(self, 
                      query: str, 
                      top_k: int = 5,
                      vector_weight: float = 0.6,
                      bm25_weight: float = 0.4) -> List[Tuple[DocumentChunk, float]]:
        """混合检索"""
        keywords = self.extract_keywords(query)
        
        # 向量检索
        query_embedding = self.embedding_model.encode([query]).tolist()
        vector_results = self.collection.query(
            query_embeddings=query_embedding,
            n_results=top_k * 2
        )
        
        vector_scores = {}
        if vector_results['ids'] and vector_results['ids'][0]:
            for doc_id, score in zip(vector_results['ids'][0], vector_results['distances'][0]):
                vector_scores[doc_id] = 1 - score
        
        # BM25检索
        bm25_scores = {}
        if self.bm25_index and keywords:
            tokenized_query = self._tokenize(' '.join(keywords))
            scores = self.bm25_index.get_scores(tokenized_query)
            
            max_score = float(scores.max()) if len(scores) > 0 else 1
            for idx, score in enumerate(scores):
                if score > 0:
                    chunk_id = self.bm25_chunk_ids[idx]
                    bm25_scores[chunk_id] = score / max_score if max_score > 0 else 0
        
        # 融合
        fused = {}
        all_ids = set(vector_scores.keys()) | set(bm25_scores.keys())
        
        for chunk_id in all_ids:
            v_score = vector_scores.get(chunk_id, 0) * vector_weight
            b_score = bm25_scores.get(chunk_id, 0) * bm25_weight
            fused[chunk_id] = v_score + b_score
        
        sorted_ids = sorted(fused.items(), key=lambda x: x[1], reverse=True)[:top_k]
        
        results = []
        for chunk_id, score in sorted_ids:
            if chunk_id in self.all_chunks:
                results.append((self.all_chunks[chunk_id], score))
        
        return results
    
    # ============== 统计方法 ==============  
    def get_stats(self) -> Dict:
        # 获取已加载的文档列表（从 chroma 中提取唯一的 source）
        try:
            # 获取所有文档的元数据
            all_data = self.collection.get()
            sources = set()
            for metadata in all_data['metadatas']:
                if metadata and 'source' in metadata:
                    sources.add(metadata['source'])
            
            return {
                "loaded_documents": len(sources),
                "total_chunks": len(all_data['ids']),
                "loaded_files": list(sources)
            }
        except Exception as e:
            return {
                "loaded_documents": len(self.loaded_files),
                "total_chunks": len(self.all_chunks),
                "loaded_files": self.loaded_files
            }