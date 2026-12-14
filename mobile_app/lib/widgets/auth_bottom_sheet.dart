import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import '../providers/app_state.dart';
import '../theme/app_theme.dart';
import 'app_logo.dart';

enum _AuthMode { login, register, otp }

class AuthBottomSheet extends StatefulWidget {
  const AuthBottomSheet({super.key});

  static Future<bool> show(BuildContext context) async {
    final result = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (context) => const AuthBottomSheet(),
    );
    return result == true;
  }

  @override
  State<AuthBottomSheet> createState() => _AuthBottomSheetState();
}

class _AuthBottomSheetState extends State<AuthBottomSheet> {
  final _formKey = GlobalKey<FormState>();
  final _fullNameController = TextEditingController();
  final _emailController = TextEditingController();
  final _passwordController = TextEditingController();
  final _otpTargetController = TextEditingController();
  final _otpCodeController = TextEditingController();
  final _otpNewPasswordController = TextEditingController();

  _AuthMode _mode = _AuthMode.login;
  bool _isSubmitting = false;
  bool _otpRequested = false;
  bool _isRecoveryPurpose = false;
  String? _errorMessage;

  @override
  void dispose() {
    _fullNameController.dispose();
    _emailController.dispose();
    _passwordController.dispose();
    _otpTargetController.dispose();
    _otpCodeController.dispose();
    _otpNewPasswordController.dispose();
    super.dispose();
  }

  void _switchMode(_AuthMode mode) {
    setState(() {
      _mode = mode;
      _errorMessage = null;
      _otpRequested = false;
    });
  }

  String _cleanExceptionMessage(Object err) {
    return err.toString().replaceFirst('Exception: ', '').trim();
  }

  Future<void> _submitEmailOrRegister(AppState state) async {
    if (!(_formKey.currentState?.validate() ?? false)) return;
    setState(() {
      _isSubmitting = true;
      _errorMessage = null;
    });

    try {
      if (_mode == _AuthMode.login) {
        await state.login(
          _emailController.text.trim(),
          _passwordController.text,
        );
      } else {
        await state.register(
          fullName: _fullNameController.text.trim(),
          email: _emailController.text.trim(),
          password: _passwordController.text,
        );
      }
      if (mounted) {
        Navigator.of(context).pop(true);
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Signed in as ${state.currentUser?.fullName ?? 'Traveler'}')),
        );
      }
    } catch (e) {
      if (mounted) {
        setState(() {
          _errorMessage = _cleanExceptionMessage(e);
        });
      }
    } finally {
      if (mounted) {
        setState(() {
          _isSubmitting = false;
        });
      }
    }
  }

  Future<void> _requestOtp(AppState state) async {
    final target = _otpTargetController.text.trim();
    if (target.isEmpty) {
      setState(() => _errorMessage = 'Please enter your email or phone number.');
      return;
    }
    setState(() {
      _isSubmitting = true;
      _errorMessage = null;
    });
    try {
      await state.sendOtp(
        target: target,
        purpose: _isRecoveryPurpose ? 'recovery' : 'login',
      );
      if (mounted) {
        setState(() => _otpRequested = true);
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('Verification code dispatched. Check your inbox.')),
        );
      }
    } catch (e) {
      if (mounted) {
        setState(() => _errorMessage = _cleanExceptionMessage(e));
      }
    } finally {
      if (mounted) {
        setState(() => _isSubmitting = false);
      }
    }
  }

  Future<void> _verifyOtp(AppState state) async {
    final target = _otpTargetController.text.trim();
    final code = _otpCodeController.text.trim();
    final newPw = _otpNewPasswordController.text;
    if (code.length < 4) {
      setState(() => _errorMessage = 'Enter the 6-digit verification code.');
      return;
    }
    if (_isRecoveryPurpose && newPw.length < 8) {
      setState(() => _errorMessage = 'Recovery requires a new password (min 8 chars).');
      return;
    }
    setState(() {
      _isSubmitting = true;
      _errorMessage = null;
    });
    try {
      await state.verifyOtp(
        target: target,
        otpCode: code,
        purpose: _isRecoveryPurpose ? 'recovery' : 'login',
        newPassword: _isRecoveryPurpose ? newPw : null,
      );
      if (mounted) {
        Navigator.of(context).pop(true);
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Welcome, ${state.currentUser?.fullName ?? 'Traveler'}!')),
        );
      }
    } catch (e) {
      if (mounted) {
        setState(() => _errorMessage = _cleanExceptionMessage(e));
      }
    } finally {
      if (mounted) {
        setState(() => _isSubmitting = false);
      }
    }
  }

  InputDecoration _inputDecoration(BuildContext context, String hint) {
    return InputDecoration(
      hintText: hint,
      filled: true,
      fillColor: AppTheme.getCardColor(context),
      border: OutlineInputBorder(
        borderRadius: BorderRadius.circular(12),
        borderSide: BorderSide(color: AppTheme.getDividerColor(context)),
      ),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(12),
        borderSide: BorderSide(color: AppTheme.getDividerColor(context)),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final state = Provider.of<AppState>(context, listen: false);
    final bottomPadding = MediaQuery.of(context).viewInsets.bottom;

    return Container(
      padding: EdgeInsets.only(
        top: 24,
        left: 24,
        right: 24,
        bottom: 24 + bottomPadding,
      ),
      decoration: BoxDecoration(
        color: AppTheme.getSurfaceColor(context),
        borderRadius: const BorderRadius.vertical(top: Radius.circular(32)),
      ),
      child: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(
              width: 40,
              height: 4,
              margin: const EdgeInsets.only(bottom: 20),
              decoration: BoxDecoration(
                color: Colors.grey.withOpacity(0.3),
                borderRadius: BorderRadius.circular(2),
              ),
            ),
            const PlanELogoIcon(size: 56),
            const SizedBox(height: 12),
            Text.rich(
              TextSpan(
                children: [
                  TextSpan(
                    text: 'Welcome to PLAN',
                    style: TextStyle(
                      fontSize: 22,
                      fontWeight: FontWeight.w900,
                      color: AppTheme.getTextColor(context),
                    ),
                  ),
                  const TextSpan(
                    text: '-E',
                    style: TextStyle(
                      fontSize: 22,
                      fontWeight: FontWeight.w900,
                      color: AppTheme.logoAccent,
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 6),
            Text(
              'Sign in with your account credentials or One-Time Code.',
              textAlign: TextAlign.center,
              style: TextStyle(
                fontSize: 13,
                color: AppTheme.getSecondaryTextColor(context),
              ),
            ),
            const SizedBox(height: 18),

            // Mode Tabs
            Row(
              children: [
                _modeTab('Sign In', _AuthMode.login),
                const SizedBox(width: 8),
                _modeTab('Register', _AuthMode.register),
                const SizedBox(width: 8),
                _modeTab('OTP / Reset', _AuthMode.otp),
              ],
            ),
            const SizedBox(height: 16),

            if (_errorMessage != null) ...[
              Container(
                width: double.infinity,
                padding: const EdgeInsets.all(12),
                margin: const EdgeInsets.only(bottom: 12),
                decoration: BoxDecoration(
                  color: AppTheme.error.withOpacity(0.12),
                  borderRadius: BorderRadius.circular(10),
                  border: Border.all(color: AppTheme.error.withOpacity(0.4)),
                ),
                child: Text(
                  _errorMessage!,
                  style: const TextStyle(color: AppTheme.error, fontSize: 12, fontWeight: FontWeight.w600),
                ),
              ),
            ],

            if (_mode != _AuthMode.otp)
              Form(
                key: _formKey,
                child: Column(
                  children: [
                    if (_mode == _AuthMode.register) ...[
                      TextFormField(
                        controller: _fullNameController,
                        textInputAction: TextInputAction.next,
                        decoration: _inputDecoration(context, 'Full name'),
                        validator: (val) =>
                            (val == null || val.trim().length < 2) ? 'Enter your full name' : null,
                      ),
                      const SizedBox(height: 12),
                    ],
                    TextFormField(
                      controller: _emailController,
                      keyboardType: TextInputType.emailAddress,
                      textInputAction: TextInputAction.next,
                      decoration: _inputDecoration(context, 'Email address'),
                      validator: (val) {
                        final trimmed = val?.trim() ?? '';
                        if (trimmed.isEmpty || !trimmed.contains('@')) {
                          return 'Enter a valid email address';
                        }
                        return null;
                      },
                    ),
                    const SizedBox(height: 12),
                    TextFormField(
                      controller: _passwordController,
                      obscureText: true,
                      textInputAction: TextInputAction.done,
                      decoration: _inputDecoration(context, 'Password'),
                      validator: (val) {
                        if (val == null || val.isEmpty) return 'Enter your password';
                        if (_mode == _AuthMode.register && val.length < 8) {
                          return 'Password must be at least 8 characters';
                        }
                        return null;
                      },
                    ),
                    const SizedBox(height: 16),
                    SizedBox(
                      width: double.infinity,
                      height: 52,
                      child: ElevatedButton(
                        style: ElevatedButton.styleFrom(
                          backgroundColor: AppTheme.brandColor,
                          foregroundColor: Colors.black,
                          elevation: 0,
                          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                        ),
                        onPressed: _isSubmitting ? null : () => _submitEmailOrRegister(state),
                        child: _isSubmitting
                            ? const SizedBox(
                                height: 20,
                                width: 20,
                                child: CircularProgressIndicator(strokeWidth: 2),
                              )
                            : Text(
                                _mode == _AuthMode.login ? 'Sign In' : 'Create Account',
                                style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 15),
                              ),
                      ),
                    ),
                  ],
                ),
              )
            else
              Column(
                children: [
                  TextFormField(
                    controller: _otpTargetController,
                    enabled: !_otpRequested,
                    keyboardType: TextInputType.emailAddress,
                    decoration: _inputDecoration(context, 'Email or phone (+880...)'),
                  ),
                  const SizedBox(height: 8),
                  CheckboxListTile(
                    contentPadding: EdgeInsets.zero,
                    dense: true,
                    title: const Text('Reset password (recovery)', style: TextStyle(fontSize: 13)),
                    value: _isRecoveryPurpose,
                    onChanged: _otpRequested
                        ? null
                        : (v) => setState(() => _isRecoveryPurpose = v ?? false),
                  ),
                  if (_otpRequested) ...[
                    const SizedBox(height: 8),
                    TextFormField(
                      controller: _otpCodeController,
                      keyboardType: TextInputType.number,
                      decoration: _inputDecoration(context, '6-digit verification code'),
                    ),
                    if (_isRecoveryPurpose) ...[
                      const SizedBox(height: 12),
                      TextFormField(
                        controller: _otpNewPasswordController,
                        obscureText: true,
                        decoration: _inputDecoration(context, 'New password (min 8 chars)'),
                      ),
                    ],
                  ],
                  const SizedBox(height: 14),
                  SizedBox(
                    width: double.infinity,
                    height: 52,
                    child: ElevatedButton(
                      style: ElevatedButton.styleFrom(
                        backgroundColor: AppTheme.brandColor,
                        foregroundColor: Colors.black,
                        elevation: 0,
                        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                      ),
                      onPressed: _isSubmitting
                          ? null
                          : () => _otpRequested ? _verifyOtp(state) : _requestOtp(state),
                      child: _isSubmitting
                          ? const SizedBox(
                              height: 20,
                              width: 20,
                              child: CircularProgressIndicator(strokeWidth: 2),
                            )
                          : Text(
                              _otpRequested ? 'Verify Code & Continue' : 'Send One-Time Code',
                              style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 15),
                            ),
                    ),
                  ),
                ],
              ),

            const SizedBox(height: 16),
            Text(
              'Apple & Google OAuth coming soon. Native passkeys enforced once OAuth SDKs are linked.',
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 11, color: AppTheme.getSecondaryTextColor(context)),
            ),
          ],
        ),
      ),
    );
  }

  Widget _modeTab(String label, _AuthMode mode) {
    final active = _mode == mode;
    return Expanded(
      child: GestureDetector(
        onTap: () => _switchMode(mode),
        child: Container(
          padding: const EdgeInsets.symmetric(vertical: 10),
          decoration: BoxDecoration(
            color: active ? AppTheme.brandColor : AppTheme.getCardColor(context),
            borderRadius: BorderRadius.circular(10),
            border: Border.all(
              color: active ? AppTheme.brandColor : AppTheme.getDividerColor(context),
            ),
          ),
          alignment: Alignment.center,
          child: Text(
            label,
            style: TextStyle(
              fontSize: 12,
              fontWeight: FontWeight.w700,
              color: active ? Colors.black : AppTheme.getTextColor(context),
            ),
          ),
        ),
      ),
    );
  }
}
