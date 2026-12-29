import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import seaborn as sns
import cartopy.crs as ccrs
import cartopy.feature as cfeature
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import PolynomialFeatures
from sklearn.metrics import classification_report, roc_auc_score
from sklearn.metrics import accuracy_score, classification_report, roc_auc_score, confusion_matrix
from sklearn.metrics import precision_recall_curve, roc_curve, auc


# load data
file_path = r"C:\Users\lyoga\Desktop\NTU\6001AI ALGORITHMS FUNDAMENTALS & APPLICATION\assignment\tsunami\earthquake_data_tsunami.csv"
df = pd.read_csv(file_path)



"""
任务：给定地震参数，预测是否会发生海啸
输入：地震特征（震级、深度、位置等）
输出：0（无海啸）或1（有海啸）

# 特征选择
features = ['magnitude', 'depth', 'sig', 'mmi', 'cdi', 'dmin', 'gap']
X = df[features]
y = df['tsunami']

# 划分训练测试集
X_train, X_test, y_train, y_test = train_test_split(
    X, y, test_size=0.2, random_state=42, stratify=y
)

# 标准化
scaler = StandardScaler()
X_train_scaled = scaler.fit_transform(X_train)
X_test_scaled = scaler.transform(X_test)

'''randomforest'''

# 训练模型
rf_model = RandomForestClassifier(
    n_estimators=100,
    max_depth=10,
    random_state=42,
    class_weight='balanced'  # 处理类别不平衡
)
rf_model.fit(X_train_scaled, y_train)

# 预测
y_pred_rf = rf_model.predict(X_test_scaled)
y_prob_rf = rf_model.predict_proba(X_test_scaled)[:, 1]

print("3. Random Forest 模型训练与评估")
print("准确率:", accuracy_score(y_test, y_pred_rf))
print("ROC AUC:", roc_auc_score(y_test, y_prob_rf))
print("\n分类报告:")
print(classification_report(y_test, y_pred_rf))
"""
