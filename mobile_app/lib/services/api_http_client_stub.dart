import 'package:http/http.dart' as http;

http.Client createPlatformHttpClient({String pinnedCertSha256 = ''}) {
  return http.Client();
}
