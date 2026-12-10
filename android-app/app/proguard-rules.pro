# pdfbox-android: шрифты и ресурсы загружаются по имени класса
-keep class com.tom_roush.pdfbox.** { *; }
-keep class com.tom_roush.fontbox.** { *; }
-dontwarn com.tom_roush.pdfbox.filter.JPXFilter
-dontwarn com.gemalto.jp2.**
-dontwarn org.bouncycastle.**

# OkHttp
-dontwarn okhttp3.internal.platform.**
-dontwarn org.conscrypt.**
-dontwarn org.openjsse.**

# EncryptedSharedPreferences / Tink
-dontwarn com.google.errorprone.annotations.**
-dontwarn javax.annotation.**
