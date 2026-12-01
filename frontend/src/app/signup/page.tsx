"use client";

import { useState, FormEvent } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { signup, ApiError } from "@/lib/api";
import { setToken } from "@/lib/auth";
import AuthLayout from "@/components/AuthLayout";
import Button from "@/components/ui/Button";
import { Field, Input } from "@/components/ui/Field";
import { AlertIcon } from "@/components/ui/icons";

export default function SignupPage() {
  const router = useRouter();
  const [businessName, setBusinessName] = useState("");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const { access_token } = await signup({ business_name: businessName, name, email, password });
      setToken(access_token);
      router.push("/inbox");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong. Please try again.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <AuthLayout
      title="Create your account"
      subtitle="Set up your business to start automating replies."
      footer={
        <>
          Already have an account?{" "}
          <Link href="/login" className="font-semibold text-link hover:underline">
            Sign in
          </Link>
        </>
      }
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        <Field label="Business name">
          {(id) => (
            <Input
              id={id}
              required
              value={businessName}
              onChange={(e) => setBusinessName(e.target.value)}
            />
          )}
        </Field>
        <Field label="Your name">
          {(id) => (
            <Input
              id={id}
              autoComplete="name"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          )}
        </Field>
        <Field label="Email">
          {(id) => (
            <Input
              id={id}
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          )}
        </Field>
        <Field label="Password" hint="At least 8 characters.">
          {(id) => (
            <Input
              id={id}
              type="password"
              autoComplete="new-password"
              required
              minLength={8}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          )}
        </Field>

        {error && (
          <div className="flex items-start gap-2 rounded-lg bg-danger-subtle px-3 py-2.5 text-[13px] font-medium text-danger-text">
            <AlertIcon size={16} className="mt-0.5 shrink-0" />
            {error}
          </div>
        )}

        <Button type="submit" loading={loading} className="w-full">
          {loading ? "Creating account" : "Create account"}
        </Button>
      </form>
    </AuthLayout>
  );
}
