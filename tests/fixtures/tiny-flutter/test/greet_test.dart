import 'package:flutter_test/flutter_test.dart';
import 'package:tiny_flutter/main.dart';

void main() {
  test('greet returns a greeting', () {
    expect(greet('flok'), 'Hello, flok!');
  });
}
