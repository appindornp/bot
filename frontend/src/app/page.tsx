"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { getToken } from "@/lib/auth";
import { PageLoader } from "@/components/ui/Spinner";

export default function Home() {
  const router = useRouter();

  useEffect(() => {
    router.replace(getToken() ? "/inbox" : "/login");
  }, [router]);

  return <PageLoader />;
}
