import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.tree import DecisionTreeClassifier
from sklearn.metrics import classification_report,roc_auc_score,confusion_matrix
import matplotlib.pyplot as plt

file_path=r"C:\Users\lyoga\Desktop\NTU\6000APPLIED AI PROGRAMMING\Rental.csv"
df = pd.read_csv(file_path)

#print(df.head(10))

features = ["Condo","Rental"]
x = df[features]
y = df["Room"]

x_train,y_train,x_test,y_test=train_test_split(x,y,test_size=0.2)
model = DecisionTreeClassifier()
model.fit(x_train,y_train)

prediction = model.predict([1,1450],[2,1450])
print(prediction)
#y_pred = model.predict(x_test)

