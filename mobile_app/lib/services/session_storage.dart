import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

abstract class SessionStorage {
  Future<String?> readToken();
  Future<void> writeToken(String token);
  Future<String?> readUserJson();
  Future<void> writeUserJson(String userJson);
  Future<void> clear();
}

class SecureSessionStorage implements SessionStorage {
  static const String _tokenKey = 'plane_auth_token';
  static const String _userKey = 'plane_auth_user';

  final FlutterSecureStorage _storage;

  SecureSessionStorage({FlutterSecureStorage? storage})
      : _storage = storage ??
            const FlutterSecureStorage(
              aOptions: AndroidOptions(encryptedSharedPreferences: true),
            );

  @override
  Future<String?> readToken() async {
    try {
      return await _storage.read(key: _tokenKey);
    } on MissingPluginException {
      return null;
    } on PlatformException {
      return null;
    }
  }

  @override
  Future<void> writeToken(String token) async {
    try {
      await _storage.write(key: _tokenKey, value: token);
    } on MissingPluginException {
      // Headless unit test fallback
    } on PlatformException {
      // Ignore unavailable keystore outside native runtimes
    }
  }

  @override
  Future<String?> readUserJson() async {
    try {
      return await _storage.read(key: _userKey);
    } on MissingPluginException {
      return null;
    } on PlatformException {
      return null;
    }
  }

  @override
  Future<void> writeUserJson(String userJson) async {
    try {
      await _storage.write(key: _userKey, value: userJson);
    } on MissingPluginException {
      // Headless unit test fallback
    } on PlatformException {
      // Ignore unavailable keystore outside native runtimes
    }
  }

  @override
  Future<void> clear() async {
    try {
      await _storage.delete(key: _tokenKey);
      await _storage.delete(key: _userKey);
    } on MissingPluginException {
      // Headless unit test fallback
    } on PlatformException {
      // Ignore unavailable keystore outside native runtimes
    }
  }
}

class InMemorySessionStorage implements SessionStorage {
  String? _token;
  String? _userJson;

  @override
  Future<String?> readToken() async => _token;

  @override
  Future<void> writeToken(String token) async {
    _token = token;
  }

  @override
  Future<String?> readUserJson() async => _userJson;

  @override
  Future<void> writeUserJson(String userJson) async {
    _userJson = userJson;
  }

  @override
  Future<void> clear() async {
    _token = null;
    _userJson = null;
  }
}
