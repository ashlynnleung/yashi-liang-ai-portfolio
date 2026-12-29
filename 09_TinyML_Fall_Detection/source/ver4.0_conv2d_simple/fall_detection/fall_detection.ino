/*
 * Fall Detection - Optimized for Actual IMU Data
 * 修正版：修复范围记录错误 + 优化陀螺仪缩放
 */

#include "TensorFlowLite.h"
#include "fall_detect_model.h"

#include "tensorflow/lite/micro/all_ops_resolver.h"
#include "tensorflow/lite/micro/micro_error_reporter.h"
#include "tensorflow/lite/micro/micro_interpreter.h"
#include "tensorflow/lite/schema/schema_generated.h"
#include "tensorflow/lite/version.h"

#include <Arduino.h>
#include <Arduino_LSM9DS1.h>

// ============== 配置参数 ==============
#define WINDOW_SIZE 100
#define NUM_FEATURES 6

// 优化后的缩放因子
// 加速度: ±1.2 × 13 = ±15.6 (接近期望范围)
// 陀螺仪: ±2000 × 0.008 = ±16 (与加速度匹配)
// #define ACCEL_SCALE 8.0f
// #define GYRO_SCALE 0.008f
#define ACCEL_SCALE 0.1f
#define GYRO_SCALE 0.1f

// 模型量化参数
#define INPUT_SCALE 0.116731f
#define INPUT_ZERO_POINT -12

#define FALL_THRESHOLD 0.4f

const int ledPin = LED_BUILTIN;

// ============== TFLite 变量 ==============
tflite::MicroErrorReporter tflErrorReporter;
const tflite::Model* tflModel = nullptr;
tflite::MicroInterpreter* tflInterpreter = nullptr;
TfLiteTensor* tflInputTensor = nullptr;
TfLiteTensor* tflOutputTensor = nullptr;

const int tensorArenaSize = 60 * 1024;
uint8_t tensorArena[tensorArenaSize];

// ============== 数据缓冲区 ==============
float inputBuffer[WINDOW_SIZE][NUM_FEATURES];
int bufferIndex = 0;
bool bufferFull = false;
int sampleCounter = 0;
unsigned long totalInferences = 0;

float outputScale = 0;
int outputZeroPoint = 0;

// 调试变量
float minInputVal = 999, maxInputVal = -999;
float minGyro = 999, maxGyro = -999;
float minAccel = 999, maxAccel = -999;

// ============== 初始化 ==============
void setup() {
  Serial.begin(115200);
  while (!Serial) delay(10);
  
  Serial.println("\n========================================");
  Serial.println("   Fall Detection - Optimized Scaling");
  Serial.println("========================================\n");
  
  pinMode(ledPin, OUTPUT);
  digitalWrite(ledPin, LOW);
  
  // 打印缩放配置
  Serial.println("[Scaling Configuration]");
  Serial.print("  ACCEL_SCALE: ");
  Serial.println(ACCEL_SCALE);
  Serial.print("  GYRO_SCALE: ");
  Serial.println(GYRO_SCALE);
  Serial.print("  Expected input range: [-13.54, 16.23]\n");
  
  // 1. 加载模型
  Serial.println("[1] Loading TFLite model...");
  tflModel = tflite::GetModel(fall_detect_model);
  if (tflModel->version() != TFLITE_SCHEMA_VERSION) {
    Serial.println("    ERROR: Model schema mismatch!");
    while (1);
  }
  Serial.println("    ✓ Model loaded");
  
  // 2. 注册操作符
  Serial.println("[2] Registering operators...");
  static tflite::AllOpsResolver resolver;
  Serial.println("    ✓ Operators registered");
  
  // 3. 创建解释器
  Serial.println("[3] Creating interpreter...");
  tflInterpreter = new tflite::MicroInterpreter(
    tflModel, resolver, tensorArena, tensorArenaSize, &tflErrorReporter
  );
  
  if (tflInterpreter == nullptr) {
    Serial.println("    ERROR: Failed to create interpreter!");
    while (1);
  }
  Serial.println("    ✓ Interpreter created");
  
  // 4. 分配张量
  Serial.println("[4] Allocating tensors...");
  TfLiteStatus allocate_status = tflInterpreter->AllocateTensors();
  
  if (allocate_status != kTfLiteOk) {
    Serial.println("    ERROR: AllocateTensors failed!");
    while (1);
  }
  Serial.println("    ✓ Tensors allocated");
  
  // 5. 获取输入输出张量
  tflInputTensor = tflInterpreter->input(0);
  tflOutputTensor = tflInterpreter->output(0);
  
  if (tflOutputTensor->type == kTfLiteInt8) {
    outputScale = tflOutputTensor->params.scale;
    outputZeroPoint = tflOutputTensor->params.zero_point;
  }
  
  // 6. 初始化IMU
  Serial.println("\n[5] Initializing IMU...");
  if (!IMU.begin()) {
    Serial.println("    ERROR: Failed to initialize IMU!");
    while (1);
  }
  Serial.println("    ✓ IMU initialized");
  
  // 7. 清空缓冲区
  memset(inputBuffer, 0, sizeof(inputBuffer));
  
  Serial.println("\n========================================\n");
  Serial.println("✅ System Ready!\n");
  Serial.println("  Perform FALL movements to test detection\n");
  
  for (int i = 0; i < 3; i++) {
    digitalWrite(ledPin, HIGH);
    delay(200);
    digitalWrite(ledPin, LOW);
    delay(200);
  }
}

// ============== 添加到缓冲区 ==============
void addToBuffer(float ax, float ay, float az, float gx, float gy, float gz) {
  if (bufferIndex < WINDOW_SIZE) {
    // 应用缩放
    float scaled_ax = ax * ACCEL_SCALE;
    float scaled_ay = ay * ACCEL_SCALE;
    float scaled_az = az * ACCEL_SCALE;
    float scaled_gx = gx * GYRO_SCALE;
    float scaled_gy = gy * GYRO_SCALE;
    float scaled_gz = gz * GYRO_SCALE;
    
    // 记录范围 - 修正：分别记录 accel 和 gyro 的所有轴
    // 记录 accel 范围（检查所有三个轴）
    if (scaled_ax < minAccel) minAccel = scaled_ax;
    if (scaled_ax > maxAccel) maxAccel = scaled_ax;
    if (scaled_ay < minAccel) minAccel = scaled_ay;
    if (scaled_ay > maxAccel) maxAccel = scaled_ay;
    if (scaled_az < minAccel) minAccel = scaled_az;
    if (scaled_az > maxAccel) maxAccel = scaled_az;
    
    // 记录 gyro 范围（检查所有三个轴）
    if (scaled_gx < minGyro) minGyro = scaled_gx;
    if (scaled_gx > maxGyro) maxGyro = scaled_gx;
    if (scaled_gy < minGyro) minGyro = scaled_gy;
    if (scaled_gy > maxGyro) maxGyro = scaled_gy;
    if (scaled_gz < minGyro) minGyro = scaled_gz;
    if (scaled_gz > maxGyro) maxGyro = scaled_gz;
    
    // 记录整体范围（所有6个轴）
    if (scaled_ax < minInputVal) minInputVal = scaled_ax;
    if (scaled_ax > maxInputVal) maxInputVal = scaled_ax;
    if (scaled_ay < minInputVal) minInputVal = scaled_ay;
    if (scaled_ay > maxInputVal) maxInputVal = scaled_ay;
    if (scaled_az < minInputVal) minInputVal = scaled_az;
    if (scaled_az > maxInputVal) maxInputVal = scaled_az;
    if (scaled_gx < minInputVal) minInputVal = scaled_gx;
    if (scaled_gx > maxInputVal) maxInputVal = scaled_gx;
    if (scaled_gy < minInputVal) minInputVal = scaled_gy;
    if (scaled_gy > maxInputVal) maxInputVal = scaled_gy;
    if (scaled_gz < minInputVal) minInputVal = scaled_gz;
    if (scaled_gz > maxInputVal) maxInputVal = scaled_gz;
    
    inputBuffer[bufferIndex][0] = scaled_ax;
    inputBuffer[bufferIndex][1] = scaled_ay;
    inputBuffer[bufferIndex][2] = scaled_az;
    inputBuffer[bufferIndex][3] = scaled_gx;
    inputBuffer[bufferIndex][4] = scaled_gy;
    inputBuffer[bufferIndex][5] = scaled_gz;
    
    bufferIndex++;
    if (bufferIndex >= WINDOW_SIZE) {
      bufferFull = true;
    }
  }
}

// ============== 运行推理 ==============
void runInference() {
  if (!bufferFull) return;
  
  unsigned long startTime = micros();
  
  // 打印输入数据范围（每30次推理）
  if (totalInferences % 30 == 0 && totalInferences > 0) {
    Serial.println("\n--- Input Range Debug ---");
    Serial.print("  Overall: [");
    Serial.print(minInputVal, 2);
    Serial.print(", ");
    Serial.print(maxInputVal, 2);
    Serial.println("]");
    Serial.print("  Accel: [");
    Serial.print(minAccel, 2);
    Serial.print(", ");
    Serial.print(maxAccel, 2);
    Serial.println("]");
    Serial.print("  Gyro: [");
    Serial.print(minGyro, 2);
    Serial.print(", ");
    Serial.print(maxGyro, 2);
    Serial.println("]");
    Serial.print("  Expected: [-13.54, 16.23]");
    Serial.println("\n-------------------------\n");
    
    // 重置范围
    minInputVal = 999; maxInputVal = -999;
    minGyro = 999; maxGyro = -999;
    minAccel = 999; maxAccel = -999;
  }
  
  // 准备 INT8 输入
  int8_t* inputData = tflInputTensor->data.int8;
  
  for (int i = 0; i < WINDOW_SIZE; i++) {
    for (int j = 0; j < NUM_FEATURES; j++) {
      float floatVal = inputBuffer[i][j];
      int quantizedVal = (int)round(floatVal / INPUT_SCALE) + INPUT_ZERO_POINT;
      
      if (quantizedVal < -128) quantizedVal = -128;
      if (quantizedVal > 127) quantizedVal = 127;
      
      inputData[i * NUM_FEATURES + j] = (int8_t)quantizedVal;
    }
  }
  
  // 执行推理
  TfLiteStatus invokeStatus = tflInterpreter->Invoke();
  unsigned long inferenceTime = micros() - startTime;
  
  if (invokeStatus != kTfLiteOk) {
    Serial.println("ERROR: Inference failed!");
    bufferFull = false;
    bufferIndex = 0;
    return;
  }
  
  // 获取输出
  int8_t* output = tflOutputTensor->data.int8;

  Serial.print(" [out0:");
  Serial.print(output[0]);
  Serial.print(", out1:");
  Serial.print(output[1]);
  Serial.print("]");

  float raw_adl = (float)(output[0] - outputZeroPoint) * outputScale;
  float raw_fall = (float)(output[1] - outputZeroPoint) * outputScale;

  // 修正：当两个输出都接近零值时，强制设为 ADL=1
  if (output[0] == -128 && output[1] == -128) {
      raw_adl = 1.0f;
      raw_fall = 0.0f;
  }

  // 归一化确保和为 1
  float sum = raw_adl + raw_fall;
  float adlProb, fallProb;

  if (sum > 0.001f) {
      adlProb = raw_adl / sum;
      fallProb = raw_fall / sum;
  } else {
      adlProb = raw_adl;
      fallProb = raw_fall;
  }
  
  totalInferences++;
  
  // 输出结果
  Serial.print("[");
  Serial.print(totalInferences);
  Serial.print("] ADL: ");
  Serial.print(adlProb, 4);
  Serial.print(" | Fall: ");
  Serial.print(fallProb, 4);
  Serial.print(" | Time: ");
  Serial.print(inferenceTime / 1000.0f, 2);
  Serial.print("ms -> ");
  
  if (fallProb > FALL_THRESHOLD) {
    Serial.println("⚠️ FALL DETECTED! ⚠️");
    digitalWrite(ledPin, HIGH);
  } else if (fallProb > 0.3) {
    Serial.println("⚠️ POSSIBLE FALL ⚠️");
    digitalWrite(ledPin, HIGH);
    delay(100);
    digitalWrite(ledPin, LOW);
  } else {
    Serial.println("OK");
    digitalWrite(ledPin, LOW);
  }
  
  bufferFull = false;
  bufferIndex = 0;
}

// ============== 主循环 ==============
void loop() {
  if (IMU.accelerationAvailable() && IMU.gyroscopeAvailable()) {
    float ax, ay, az, gx, gy, gz;
    IMU.readAcceleration(ax, ay, az);
    IMU.readGyroscope(gx, gy, gz);
    
    sampleCounter++;
    if (sampleCounter >= 1) {
      sampleCounter = 0;
      addToBuffer(ax, ay, az, gx, gy, gz);
    }
  }
  
  if (bufferFull) {
    runInference();
  }
  
  delay(1);
}