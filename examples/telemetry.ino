#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
// Call from network task, not local warning loop. Provide actual CA.
extern const char* ROOT_CA;
const char* LOG_URL = "https://YOUR-FLASK-HOST/api/logs";
bool sendTelemetry(float roll,float pitch,float distance){
  if(WiFi.status()!=WL_CONNECTED) return false;
  WiFiClientSecure client; client.setCACert(ROOT_CA);
  HTTPClient http; http.setTimeout(3000); http.setConnectTimeout(3000);
  if(!http.begin(client,LOG_URL)) return false;
  http.addHeader("Content-Type","application/json");
  StaticJsonDocument<256> doc;
  doc["roll"]=roll; doc["pitch"]=pitch;
  doc["distance"]=distance;
  String body; serializeJson(doc,body);
  int status=http.POST(body); http.end(); return status==201;
}
